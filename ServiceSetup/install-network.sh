#!/bin/bash
# Install the optional networking service without starting it or changing profiles.
set -euo pipefail
if (( EUID != 0 )); then
    echo "Run with sudo: sudo bash ServiceSetup/install-network.sh" >&2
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
install -m 644 "$source_dir/WiFiConfig/network_manager.py" /usr/local/lib/budenkiln/
for unit in budenkiln-network.service budenkiln-network-recovery.service budenkiln-network-recovery.timer; do
    install -m 644 "$source_dir/ServiceSetup/$unit" /etc/systemd/system/
done
if [[ ! -e /etc/default/budenkiln-network ]]; then
    install -m 644 "$source_dir/ServiceSetup/budenkiln-network.default" /etc/default/budenkiln-network
fi
systemctl daemon-reload
echo "Installed. Configure saved profiles, then enable budenkiln-network.service; see ServiceSetup/networking.txt."
