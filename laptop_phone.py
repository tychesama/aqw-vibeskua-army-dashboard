"""Launch Army Monitor on a Windows laptop for one phone on private Wi-Fi."""

import argparse
import json
import os
import subprocess
import sys
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8765
PRIVATE = tuple(IPv4Network(block) for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
WIFI_QUERY = r'''
$ErrorActionPreference = 'Stop'
$result = @(
    foreach ($nic in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($nic.NetworkInterfaceType -ne 'Wireless80211' -or $nic.OperationalStatus -ne 'Up') { continue }
        $properties = $nic.GetIPProperties()
        $ipv4 = $properties.GetIPv4Properties()
        if ($null -eq $ipv4) { continue }
        $profile = Get-NetConnectionProfile -InterfaceIndex $ipv4.Index -ErrorAction SilentlyContinue
        foreach ($entry in $properties.UnicastAddresses) {
            if ($entry.Address.AddressFamily -eq 'InterNetwork') {
                @{ address = $entry.Address.ToString(); mask = $entry.IPv4Mask.ToString(); private = ($profile.NetworkCategory -contains 'Private') }
            }
        }
    }
)
ConvertTo-Json -InputObject $result -Compress
'''


def private_ipv4(value):
    result = IPv4Address(value)
    if not any(result in block for block in PRIVATE):
        raise ValueError('Use a private IPv4 address from your home Wi-Fi.')
    return result


def choose_wifi(phone, interfaces):
    phone = private_ipv4(phone)
    matches = set()
    for interface in interfaces:
        if interface.get('private') is not True:
            continue
        try:
            address = private_ipv4(interface['address'])
            network = IPv4Network((str(address), interface['mask']), strict=False)
        except (KeyError, ValueError):
            continue
        if phone in network and phone not in (address, network.network_address, network.broadcast_address):
            matches.add(address)
    if not matches:
        raise ValueError('No matching Private Wi-Fi IPv4 was found. Check both devices are on the same trusted Wi-Fi and Windows marks it Private.')
    if len(matches) != 1:
        raise ValueError('More than one Wi-Fi address matches this phone. Disconnect the extra adapter and try again.')
    return str(matches.pop())


def firewall(laptop, phone, install):
    script = ROOT / 'phone-firewall.ps1'
    if not install:
        check = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', str(script),
                                '-Laptop', laptop, '-Phone', phone, '-Check'], timeout=15)
        return check.returncode == 0
    # Only the fixed helper is elevated; the dashboard itself runs as the logged-in user.
    arguments = f'-NoProfile -ExecutionPolicy RemoteSigned -File "{script}" -Laptop {laptop} -Phone {phone}'
    quoted = arguments.replace("'", "''")
    command = f"$ErrorActionPreference='Stop'; $p=Start-Process powershell.exe -Verb RunAs -ArgumentList '{quoted}' -Wait -PassThru; exit $p.ExitCode"
    return subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command], timeout=90).returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phone', help='IPv4 of the phone on the same Wi-Fi (otherwise prompted)')
    parser.add_argument('--logs', action=argparse.BooleanOptionalAction, help='Capture script logs (on by default)')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.exit(2, 'Run this launcher on the Windows laptop that runs VibeSkua.\n')
    try:
        phone = str(private_ipv4(args.phone or input('Phone Wi-Fi IPv4: ').strip()))
        scan = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', WIFI_QUERY], check=True,
                              stdout=subprocess.PIPE, text=True, timeout=15)
        laptop = choose_wifi(phone, json.loads(scan.stdout))
        if not firewall(laptop, phone, install=False):
            print(f'Windows Firewall needs a Private Wi-Fi rule for {phone} only (TCP {PORT}).')
            if input('Ask Windows for permission to add this rule? [y/N] ').strip().lower() != 'y':
                return 1
            if not firewall(laptop, phone, install=True):
                raise RuntimeError('Firewall setup was not completed; the dashboard was not started.')
        print(f'Open http://{laptop}:{PORT}/ on {phone}. Leave this window open.', flush=True)
        env = dict(os.environ, VIBESKUA_PROFILE='phone', VIBESKUA_PHONE_IP=phone)
        if args.logs is not None:
            env['VIBESKUA_SHOW_LOGS'] = '1' if args.logs else '0'
        env['VIBESKUA_RESET_FROM'] = phone if env.get('VIBESKUA_SHOW_LOGS', '1') == '1' else ''
        return subprocess.call([sys.executable, '-m', 'uvicorn', 'app:app', '--host', laptop, '--port', str(PORT),
                                '--no-access-log', '--no-proxy-headers'], cwd=ROOT, env=env)
    except KeyboardInterrupt:
        return 0
    except (ValueError, KeyError, RuntimeError, OSError, EOFError, subprocess.SubprocessError) as error:
        print(f'Phone mode could not start: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
