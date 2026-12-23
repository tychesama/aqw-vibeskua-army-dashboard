"""Allowlisted, human-triggered actions against verified local VibeSkua workers."""

import json
import re
from http.client import HTTPConnection, HTTPException
from threading import Lock
from time import monotonic, sleep

from monitor import get_status, public_status, read_port

ACTIONS = {'login', 'start', 'stop', 'reset'}
ROUTES = {'login': '/api/player/relog', 'start': '/api/scripts/start', 'stop': '/api/scripts/stop', 'home': '/api/packet/send'}
MAX_TARGETS = 24
POST_TIMEOUT = 12


class WorkerChanged(ValueError):
    pass


def post_worker(port, action, body=b'{}'):
    conn = HTTPConnection('127.0.0.1', port, timeout=POST_TIMEOUT)
    try:
        conn.request('POST', ROUTES[action], body=body, headers={'Content-Type':'application/json','Accept':'application/json'})
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != 'application/json':
            return False
        body = response.read(65537)
        if len(body) > 65536:
            return False
        data = json.loads(body)
        return isinstance(data, dict) and data.get('success') is True
    finally:
        conn.close()


def verify_target(target, listeners):
    def owns_port():
        return read_port(target.marker) == target.port and (target.pid, target.port) in listeners()

    if not owns_port():
        raise WorkerChanged('Worker registration changed')
    raw = get_status(target.port)
    public_status(raw, target.username)
    if not owns_port():
        raise WorkerChanged('Worker changed during status check')
    return raw


def make_result(target, state, message):
    return {'worker_id':target.key, 'username':target.username, 'state':state, 'message':message}


def is_online(raw):
    return raw.get('logged_in') is True and raw.get('playing') is True


def loaded_script(raw):
    return raw.get('loaded_script_path') or raw.get('loaded_script')


def await_login(target, listeners, previous):
    deadline = monotonic() + 35
    saw_offline = not is_online(previous)
    while monotonic() < deadline:
        raw = verify_target(target, listeners)
        saw_offline |= not is_online(raw)
        old_count, new_count = previous.get('relogins'), raw.get('relogins')
        counted = type(old_count) is int and type(new_count) is int and new_count > old_count
        if is_online(raw) and (saw_offline or counted):
            return raw
        sleep(.75)
    return None


def is_house(raw):
    name = str(raw.get('map') or '').casefold()
    return name == 'house' or name.startswith('house-')


def run_worker(target, action, listeners, progress=lambda *_: None):
    phase = 'verify'
    try:
        raw = verify_target(target, listeners)
        loaded = loaded_script(raw)
        result = lambda state, message: make_result(target, state, message)
        if action in ('stop', 'reset'):
            if action == 'reset' and (not isinstance(loaded, str) or not loaded.strip()):
                return result('skipped','No script is loaded; nothing was changed.')
            if not re.fullmatch(r'[A-Za-z0-9 _.-]{1,64}', target.username):
                return result('skipped','Account name cannot be used for a house transfer.')
            if not is_online(raw):
                return result('skipped','Not in game; use Relogin first.')
            if raw['script_running']:
                phase = 'stop-home'
                progress('Stopping script…')
                if not post_worker(target.port,'stop'):
                    return result('uncertain','Stop unconfirmed; house transfer was not sent.')
                raw = verify_target(target,listeners)
                if raw['script_running'] or not is_online(raw):
                    return result('uncertain','Script or connection changed; house transfer was not sent.')
            phase = 'home'
            progress('Going home…')
            body = json.dumps({'packet':f'%xt%zm%house%1%{target.username}%'}).encode()
            if not post_worker(target.port,'home',body):
                return result('uncertain','House transfer unconfirmed; check the worker.')
            location = lambda reading: tuple(reading.get(field) for field in ('map','room_id','cell','pad'))
            saw_departure = not is_house(raw)
            for _ in range(9):
                observed = verify_target(target,listeners)
                if observed['script_running']:
                    return result('uncertain','Script is running again; check the worker.')
                if action == 'reset' and loaded_script(observed) != loaded:
                    return result('uncertain','Loaded script changed; Start was not sent.')
                saw_departure |= is_online(observed) and not is_house(observed)
                if is_online(observed) and is_house(observed) and (saw_departure or location(observed) != location(raw)):
                    if action == 'stop':
                        return result('confirmed','Script is stopped and a house transfer was observed.')
                    raw = observed
                    break
                sleep(.5)
            else:
                return result('uncertain','House arrival could not be confirmed; Start was not sent.') if action == 'reset' else result('accepted','House transfer requested; arrival could not be confirmed.')
        if action not in ('login','start','reset'):
            return result('skipped','Unknown action.')
        if not isinstance(loaded,str) or not loaded.strip():
            return result('skipped','No script is loaded.')
        if action == 'login':
            phase = 'login'
            progress('Logging in…')
            if not post_worker(target.port, 'login'):
                return result('rejected','VibeSkua did not accept relogin; script was not started.')
            raw = await_login(target,listeners,raw)
            if raw is None:
                return result('uncertain','Reconnect was not confirmed; script was not started.')
            if loaded_script(raw) != loaded:
                return result('uncertain','Reconnected, but the loaded script changed; Start was not sent.')
        if not is_online(raw):
            return make_result(target,'skipped','Not logged into the game. Use Login first.')
        if raw['script_running']:
            phase = 'stop'
            progress('Stopping script…')
            if not post_worker(target.port,'stop'):
                return make_result(target,'uncertain','Could not confirm stop; Start was not sent.')
            phase = 'before-start'
            refreshed = verify_target(target,listeners)
            if refreshed['script_running'] or (refreshed.get('loaded_script_path') or refreshed.get('loaded_script')) != loaded:
                return make_result(target,'uncertain','Script still running or selection changed; Start was not sent.')
            if refreshed.get('logged_in') is not True or refreshed.get('playing') is not True:
                return make_result(target,'uncertain','Game connection changed after stop; Start was not sent.')
        phase = 'start'
        progress('Starting script…')
        if not post_worker(target.port,'start'):
            return make_result(target,'uncertain','Start was not confirmed; check the worker before retrying.')
        phase = 'verify-start'
        confirmed = verify_target(target,listeners)
        if confirmed['script_running'] and not confirmed['script_paused'] and (confirmed.get('loaded_script_path') or confirmed.get('loaded_script')) == loaded:
            return make_result(target,'confirmed','Loaded script is running.')
        return make_result(target,'accepted','Start accepted; running state is not confirmed yet.')
    except (OSError, ValueError, HTTPException):
        messages = {'verify':'Could not verify the worker; no command sent.',
                    'login':'Relogin unconfirmed; script was not started.',
                    'stop':'Stop unconfirmed; Start was not sent.',
                    'stop-home':'Stop unconfirmed; house transfer was not sent.',
                    'home':'House transfer unconfirmed; check worker status.',
                    'before-start':'Worker could not be verified after Stop; Start was not sent.',
                    'start':'Start unconfirmed; check worker status before retrying.',
                    'verify-start':'Start accepted; worker could not be checked afterward.'}
        state = 'skipped' if phase == 'verify' else 'accepted' if phase == 'verify-start' else 'uncertain'
        return make_result(target,state,messages[phase])


class CommandRunner:
    def __init__(self, monitor):
        self.monitor = monitor
        self.lock = Lock()
        self.cooldowns = {}
        self.progress = {}
        self.batch = None

    def status(self):
        now = monotonic()
        phases = {key: 'Settling…' for key, until in self.cooldowns.copy().items() if until > now}
        phases.update(self.progress.copy())
        return {'busy': self.lock.locked(), 'phases': phases, 'batch': self.batch}

    def run(self, action, keys):
        if action not in ACTIONS or not 1 <= len(keys) <= MAX_TARGETS or len(set(keys)) != len(keys):
            raise ValueError('Invalid action or selection')
        if any(not re.fullmatch(r'[A-Za-z0-9_-]{16}',key) for key in keys):
            raise ValueError('Invalid worker identifier')
        if not self.lock.acquire(blocking=False):
            return None
        try:
            results = []
            self.progress = dict.fromkeys(keys, 'Queued…')
            self.cooldowns = {key: until for key,until in self.cooldowns.items() if until > monotonic()}
            for completed, key in enumerate(keys):
                self.batch = {'completed':completed, 'total':len(keys)}
                target = self.monitor.command_target(key)
                if target is None:
                    results.append({'worker_id':key,'state':'skipped','message':'Worker is no longer fresh; nothing sent.'})
                    continue
                if key in self.cooldowns:
                    results.append(make_result(target,'skipped','A recent command is still settling. Check the worker first.'))
                    continue
                outcome = run_worker(target,action,self.monitor.listeners,lambda text: self.progress.update({key:text}))
                results.append(outcome)
                self.progress.pop(key, None)
                if outcome['state'] in ('accepted','confirmed','uncertain'):
                    self.cooldowns[key] = monotonic() + (30 if action == 'login' else 8)
            return results
        finally:
            self.progress = {}
            self.batch = None
            self.lock.release()
