import asyncio
import os
from base64 import b64encode
from contextlib import asynccontextmanager, suppress
from ipaddress import IPv4Address
from pathlib import Path
from secrets import compare_digest
from tempfile import gettempdir
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from commands import CommandRunner, MAX_TARGETS
from laptop_phone import private_ipv4
from monitor import DiscoveryMonitor, Monitor, POLL_SECONDS, WorkerTarget, logs_enabled

ROOT = Path(__file__).resolve().parent
RESET_REQUEST = ROOT / '.reset-logs'


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['login', 'start', 'stop', 'reset']
    targets: list[str] = Field(min_length=1, max_length=MAX_TARGETS)


def site_host(request):
    app = request.scope.get('app')
    return getattr(app.state, 'site_host', None) if app else None


def site_origin(request):
    host = site_host(request)
    if not host or request.scope.get('scheme') != 'https' or not request.scope.get('server'):
        return None
    port = request.scope['server'][1]
    authority = host if port == 443 else f'{host}:{port}'
    return f'https://{authority}' if request.headers.get('host') == authority else None


def command_origin(request):
    if site_host(request):
        return site_origin(request)
    if not request.client or not request.scope.get('server'):
        return None
    raw_host, port = request.scope['server']
    try:
        host, client = IPv4Address(raw_host), IPv4Address(request.client.host)
    except ValueError:
        return None
    scheme = request.scope.get('scheme', 'http')
    if scheme != 'https' and not (scheme == 'http' and host.is_loopback and client.is_loopback):
        return None
    authority = str(host) if (scheme, port) in (('http', 80), ('https', 443)) else f'{host}:{port}'
    if request.headers.get('host') != authority:
        return None
    return f'{scheme}://{authority}'


def reset_origin(request):
    if site_host(request):
        return site_origin(request)
    if not request.client or not request.scope.get('server'):
        return None
    raw_host, port = request.scope['server']
    try:
        host = IPv4Address(raw_host)
        client = IPv4Address(request.client.host)
        configured = os.getenv('VIBESKUA_RESET_FROM', '').strip()
        allowed = IPv4Address(configured) if configured else None
    except ValueError:
        return None
    if client != host and not client.is_loopback and client != allowed:
        return None
    scheme = request.scope.get('scheme', 'http')
    authority = str(host) if (scheme, port) in (('http', 80), ('https', 443)) else f'{host}:{port}'
    if request.headers.get('host') != authority:
        return None
    return f'{scheme}://{authority}'


def target_from_env():
    pid = os.getenv('VIBESKUA_PID', '').strip()
    username = os.getenv('VIBESKUA_USERNAME', '').strip()
    if not pid and not username:
        return None
    if not pid.isascii() or not pid.isdecimal() or len(pid) > 10 or not 0 < int(pid) <= 4294967295 or not 0 < len(username) <= 160:
        raise ValueError('Set both VIBESKUA_PID (worker PID) and VIBESKUA_USERNAME (account name).')
    return WorkerTarget(Path(gettempdir()) / 'VibeSkuaTabs' / f'{int(pid)}.remote.txt', username)


async def collect(monitor):
    while True:
        try:
            RESET_REQUEST.unlink()
        except OSError:
            pass
        else:
            monitor.reset_logs()
        await asyncio.to_thread(monitor.poll_once)
        await asyncio.sleep(POLL_SECONDS)


@asynccontextmanager
async def lifespan(app):
    app.state.site_host = os.getenv('VIBESKUA_SITE_HOST') or None
    site_password = os.getenv('VIBESKUA_SITE_PASSWORD', '')
    if app.state.site_host and not (12 <= len(site_password) <= 128 and site_password.isascii() and site_password.isprintable()):
        raise RuntimeError('HTTPS site mode requires a separate site password (12–128 printable ASCII characters).')
    app.state.site_auth = b'Basic ' + b64encode(b'monitor:' + site_password.encode('ascii')) if app.state.site_host else None
    profile = os.getenv('VIBESKUA_PROFILE', '').strip()
    app.state.profile = profile if profile in ('vm', 'phone') else 'standard'
    app.state.phone_ip = str(private_ipv4(os.getenv('VIBESKUA_PHONE_IP', ''))) if profile == 'phone' else None
    target = target_from_env()
    automatic = target is None and os.name == 'nt'
    monitor = app.state.monitor = DiscoveryMonitor(Path(gettempdir()) / 'VibeSkuaTabs') if automatic else Monitor(target)
    passphrase = os.getenv('VIBESKUA_COMMAND_PASSPHRASE', '')
    app.state.command_passphrase = passphrase.encode('ascii') if 12 <= len(passphrase) <= 128 and passphrase.isascii() and passphrase.isprintable() else None
    app.state.command_runner = CommandRunner(monitor) if automatic and app.state.command_passphrase else None
    task = asyncio.create_task(collect(monitor)) if target or automatic else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(lifespan=lifespan, openapi_url=None)


def phone_request_allowed(request, phone_ip):
    if not request.client or request.client.host != phone_ip or not request.scope.get('server'):
        return False
    host, port = request.scope['server']
    authority = host if port == 80 else f'{host}:{port}'
    return request.headers.get('host') == authority


@app.middleware('http')
async def restrict_phone_profile(request: Request, call_next):
    if site_host(request):
        headers = {'Cache-Control': 'no-store'}
        if not site_origin(request):
            return JSONResponse({'detail': 'Use the configured HTTPS dashboard address.'}, status_code=403, headers=headers)
        browser_auth = request.headers.get('authorization', '').encode('latin-1')
        if len(browser_auth) > 256 or not compare_digest(browser_auth, request.app.state.site_auth):
            headers['WWW-Authenticate'] = 'Basic realm="Ultra Rare Monitor"'
            return JSONResponse({'detail': 'Dashboard sign-in required.'}, status_code=401, headers=headers)
    phone_ip = request.app.state.phone_ip
    if phone_ip and not phone_request_allowed(request, phone_ip):
        return JSONResponse({'detail': 'This dashboard is restricted to the selected phone.'}, status_code=403,
                            headers={'Cache-Control': 'no-store'})
    return await call_next(request)


@app.get('/')
async def index():
    return FileResponse(ROOT / 'index.html', headers={'Cache-Control': 'no-store'})


@app.get('/api/snapshot')
async def snapshot(request: Request):
    data = app.state.monitor.snapshot()
    data['logs_enabled'] = logs_enabled()
    runner = getattr(app.state, 'command_runner', None)
    if runner and command_origin(request):
        data['command_status'] = runner.status()
    data['profile'] = app.state.profile
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


@app.get('/api/reset-access')
async def reset_access(request: Request):
    return JSONResponse({'allowed': bool(reset_origin(request))}, headers={'Cache-Control': 'no-store'})


@app.post('/api/logs/reset', status_code=202)
async def request_log_reset(request: Request):
    origin = reset_origin(request)
    if not origin or request.headers.get('origin') != origin or request.headers.get('x-army-reset') != 'confirmed':
        raise HTTPException(status_code=403, detail='Reset is only available from an authorized dashboard address.')
    try:
        RESET_REQUEST.touch()
    except OSError as error:
        raise HTTPException(status_code=503, detail='Could not write the reset request.') from error
    return {'reset_requested': True}


@app.get('/api/commands/access')
async def command_access(request: Request):
    enabled = request.app.state.command_runner is not None and bool(command_origin(request))
    return JSONResponse({'enabled':enabled}, headers={'Cache-Control':'no-store'})


@app.post('/api/performance/reset')
async def request_performance_reset(request: Request):
    origin = reset_origin(request)
    if not origin or request.headers.get('origin') != origin or request.headers.get('x-baseline-reset') != 'confirmed':
        raise HTTPException(status_code=403, detail='Reset is only available from an authorized dashboard address.')
    generation = request.app.state.monitor.reset_performance()
    return JSONResponse({'performance_generation': generation}, headers={'Cache-Control':'no-store'})


@app.post('/api/commands')
async def send_commands(request: Request):
    runner = request.app.state.command_runner
    origin = command_origin(request)
    if runner is None or not origin or request.headers.get('origin') != origin:
        raise HTTPException(403, 'Commands are unavailable on this connection.')
    supplied = request.headers.get('x-dashboard-command', '' if site_host(request) else request.headers.get('authorization', ''))
    if not supplied.startswith('Bearer ') or len(supplied) > 135 or not compare_digest(supplied[7:].encode(), request.app.state.command_passphrase):
        raise HTTPException(401, 'Command passphrase was not accepted.')
    length = request.headers.get('content-length', '')
    if not length.isascii() or not length.isdecimal() or len(length) > 4 or int(length) > 4096:
        raise HTTPException(413, 'Command request is missing a bounded body.')
    try:
        body = CommandRequest.model_validate_json(await request.body())
        result = await asyncio.to_thread(runner.run, body.action, body.targets)
    except (ValidationError, ValueError) as error:
        raise HTTPException(400, 'Invalid command or selection.') from error
    if result is None:
        raise HTTPException(409, 'Another batch is already running.')
    return JSONResponse({'results':result},headers={'Cache-Control':'no-store'})
