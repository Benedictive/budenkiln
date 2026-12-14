#!/bin/bash
# Install the optional networking service without starting it or changing profiles.
set -euo pipefail
if (( EUID != 0 )); then
    echo "Run with sudo: sudo bash scripts/install-network.sh" >&2
    exit 1
fi
for command in python3 nmcli iw systemctl; do
    command -v "$command" >/dev/null || {
        echo "Missing $command; install python3, network-manager and iw first." >&2
        exit 1
    }
done
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
install -d -m 755 /usr/local/lib/budenkiln
install -m 644 "$source_dir/system/networking/manager.py" /usr/local/lib/budenkiln/network_manager.py
for unit in budenkiln-network.service budenkiln-network-recovery.service budenkiln-network-recovery.timer; do
    install -m 644 "$source_dir/deploy/systemd/$unit" /etc/systemd/system/
done
if [[ ! -e /etc/default/budenkiln-network ]]; then
    install -m 644 "$source_dir/deploy/config/network.env.example" /etc/default/budenkiln-network
fi
shared_dns=/etc/NetworkManager/dnsmasq-shared.d
install -d -m 755 "$shared_dns"
if [[ ! -e $shared_dns/budenkiln.conf ]]; then
    install -m 644 "$source_dir/deploy/config/hotspot-dns.conf" "$shared_dns/budenkiln.conf"
fi
systemctl daemon-reload
echo "Installed. Configure saved profiles, then enable budenkiln-network.service; see docs/networking.md."
