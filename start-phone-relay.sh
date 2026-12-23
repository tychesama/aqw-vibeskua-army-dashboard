#!/usr/bin/env bash
# Start the private dashboard-only relay on Fedora. No permanent firewall changes.
set -euo pipefail
if [[ $# -ne 2 ]]; then
    printf 'Usage: bash start-phone-relay.sh PHONE_IPV4 VM_IPV4\n' >&2
    exit 2
fi
phone=$(python3 -c 'import ipaddress, sys; print(ipaddress.IPv4Address(sys.argv[1]))' "$1")
vm=$(python3 -c 'import ipaddress, sys; print(ipaddress.IPv4Address(sys.argv[1]))' "$2")
route=$(ip -j -4 route get "$phone" | python3 -c '
import json, sys
route, = json.load(sys.stdin)
if route.get("gateway") or not route.get("prefsrc") or not route.get("dev"):
    sys.exit("Phone must be on the same Wi-Fi network as Fedora.")
print(route["dev"], route["prefsrc"])
')
read -r device bind <<< "$route"
if [[ ! -d "/sys/class/net/$device/wireless" && ! -e "/sys/class/net/$device/phy80211" ]]; then
    printf 'The route to %s is not on a Fedora Wi-Fi interface. Check the phone address.\n' "$phone" >&2
    exit 2
fi
zone=$(firewall-cmd "--get-zone-of-interface=$device" || true)
if [[ -z "$zone" || "$zone" == 'no zone' ]]; then
    zone=$(firewall-cmd --get-default-zone)
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rule="rule family=ipv4 source address=$phone/32 port port=8766 protocol=tcp accept"
printf 'Allowing only %s to reach port 8766 for up to one hour.\n' "$phone"
sudo firewall-cmd "--zone=$zone" "--add-rich-rule=$rule" --timeout=1h
exec python3 "$root/phone_relay.py" --bind "$bind" --phone "$phone" --vm "$vm"
