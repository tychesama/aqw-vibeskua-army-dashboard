"""Launch Army Monitor with human-confirmed commands explicitly enabled."""

import argparse
import getpass
import os
import re
import subprocess
import sys
import warnings
from ipaddress import IPv4Address
from pathlib import Path

from laptop_phone import choose_wifi, firewall, private_ipv4, WIFI_QUERY

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('launcher', choices=('commands',), nargs='?', help=argparse.SUPPRESS)
    parser.add_argument('--host', type=IPv4Address, default=IPv4Address('127.0.0.1'))
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--cert', type=Path, help='Trusted TLS server certificate in PEM format')
    parser.add_argument('--key', type=Path, help='TLS private key in PEM format')
    parser.add_argument('--phone', type=private_ipv4, help='Limit a TLS laptop session to this phone')
    parser.add_argument('--reset-from', type=private_ipv4, help='Trusted IP permitted to reset captured logs')
    parser.add_argument('--logs', action=argparse.BooleanOptionalAction, help='Capture script logs (on by default)')
    parser.add_argument('--site', metavar='HOSTNAME', help='Serve a DNS hostname with a browser password prompt (requires TLS)')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.exit(2,'Run command mode inside Windows, where VibeSkua is running.\n')
    tls = bool(args.cert and args.key)
    if bool(args.cert) != bool(args.key) or not (1024 <= args.port <= 65535 or args.site and args.port == 443):
        parser.error('Provide both TLS files or neither; use port 1024–65535, or 443 in site mode.')
    if args.site and (not tls or args.phone):
        parser.error('Site mode requires TLS files and cannot be combined with --phone.')
    if args.site and (len(args.site) > 253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?', args.site)):
        parser.error('Pass a lowercase DNS hostname without a scheme or port to --site.')
    if (not args.host.is_loopback or args.phone) and not tls:
        parser.error('Remote commands require a trusted TLS certificate and private key.')
    if not args.host.is_loopback:
        try:
            private_ipv4(args.host)
        except ValueError as error:
            parser.error(str(error))
    if tls and (not args.cert.is_file() or not args.key.is_file()):
        parser.error('The TLS certificate or key file is missing.')
    if args.phone:
        import json
        try:
            scan = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',WIFI_QUERY],
                                  check=True,stdout=subprocess.PIPE,text=True,timeout=15)
            laptop = choose_wifi(str(args.phone),json.loads(scan.stdout))
            if str(args.host) not in ('127.0.0.1', laptop) or args.port != 8765:
                parser.error('Phone command mode uses the matching laptop Wi-Fi interface on port 8765.')
            args.host = IPv4Address(laptop)
            if not firewall(laptop,str(args.phone),install=False):
                if input('Allow this phone through Windows Firewall on port 8765? [y/N] ').strip().lower() != 'y' or not firewall(laptop,str(args.phone),install=True):
                    parser.exit(1,'Firewall setup was not completed.\n')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            parser.exit(1,f'Could not configure phone access: {error}\n')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            passphrase = getpass.getpass('Set a separate dashboard command passphrase (12+ characters): ')
            site_password = getpass.getpass('Set the browser login password for monitor (12+ characters): ') if args.site else ''
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
            parser.exit(1,'A hidden terminal prompt is required.\n')
    if not (12 <= len(passphrase) <= 128 and passphrase.isascii() and passphrase.isprintable()):
        parser.error('Use 12 to 128 printable ASCII characters.')
    if args.site and (site_password == passphrase or not (12 <= len(site_password) <= 128 and site_password.isascii() and site_password.isprintable())):
        parser.error('Use a different site password with 12 to 128 printable ASCII characters.')
    env = dict(os.environ, VIBESKUA_PID='', VIBESKUA_USERNAME='', VIBESKUA_COMMAND_PASSPHRASE=passphrase,
               VIBESKUA_PROFILE='phone' if args.phone else 'vm' if not args.host.is_loopback else '',
               VIBESKUA_PHONE_IP=str(args.phone or ''),
               VIBESKUA_RESET_FROM=str(args.phone or args.reset_from or ''))
    if args.logs is not None:
        env['VIBESKUA_SHOW_LOGS'] = '1' if args.logs else '0'
    if args.site:
        env.update(VIBESKUA_SITE_HOST=args.site, VIBESKUA_SITE_PASSWORD=site_password)
    command = [sys.executable,'-m','uvicorn','app:app','--host',str(args.host),'--port',str(args.port),
               '--no-access-log','--no-proxy-headers']
    if tls:
        command += ['--ssl-certfile',str(args.cert.resolve()),'--ssl-keyfile',str(args.key.resolve())]
    authority = args.site or str(args.host)
    if args.port != 443:
        authority += f':{args.port}'
    print(f"Open {'https' if tls else 'http'}://{authority}/ after the server starts.", flush=True)
    try:
        return subprocess.call(command,env=env,cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
