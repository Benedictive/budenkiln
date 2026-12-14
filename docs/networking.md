# Networking

`system/networking/manager.py` is a standalone standard-library daemon using
NetworkManager and `iw`. It is installed independently of the application venv.

## Policy

The hotspot is the default way to use the kiln. Joining a saved Wi-Fi network
is useful for maintenance and development.

- On the first service start of each boot, make the hotspot available even if
  NetworkManager has already joined a saved network. If NetworkManager is
  already bringing up the hotspot, give it up to 15 seconds to finish before
  retrying. Give users at least 30 seconds to connect after the hotspot is ready.
  Restarting the service later keeps a working client connection.
- Keep the hotspot up while any device is connecting or connected. After 30
  seconds with no clients, scan for known networks with the hotspot still up.
  Repeat every 30 seconds while idle, or after three minutes if a scan fails
  or times out. Check for hotspot clients again before switching.
- Try visible saved client profiles with autoconnect enabled. Higher priority
  wins, with most recently used first on ties. Keep a working connection even
  without Internet. Allow 30 seconds for an in-progress NetworkManager
  reconnect after a link loss, then fall back to the hotspot if needed.
- Allow 20 seconds per activation attempt and stop starting new attempts when
  the 60-second selection window runs out. Restore the hotspot if the switch
  fails. An independent 90-second watchdog stops the policy and restores the
  hotspot if switching stalls. Inspect logs before restarting the policy after
  watchdog recovery.
- The force-hotspot override keeps the hotspot active until cleared or rebooted.

## Setup

Save system-wide profiles/credentials using `sudo nmtui`. The hotspot profile must
be named `Hotspot` by default, use AP mode, and share IPv4. Configure client
preferences, then install from the repository root:

```bash
sudo nmcli connection modify "<saved-client-profile>" connection.autoconnect yes connection.autoconnect-priority 100
sudo nmcli connection modify Hotspot connection.autoconnect yes connection.autoconnect-priority -999 802-11-wireless-security.pmf disable
sudo bash scripts/install-network.sh
sudo systemctl enable --now budenkiln-network.service
```

Repeat the client command for each network. Interface/profile overrides live in
`/etc/default/budenkiln-network` (defaults: `wlan0`, `Hotspot`). No credentials are
created or logged by the daemon. It uses the system Python, not an application
release. The installed path remains `/usr/local/lib/budenkiln/network_manager.py`.

When upgrading an existing installation, run the installer and restart
`budenkiln-network.service`. The first run of this policy opens the hotspot,
so reconnect there if you were using SSH over client Wi-Fi.

## Hotspot address

Open `http://budenkiln` after joining the hotspot. The installer adds a DNS entry
for `budenkiln` in `/etc/NetworkManager/dnsmasq-shared.d/budenkiln.conf`. It is
loaded when NetworkManager starts shared IPv4 networking for the hotspot. On an
ordinary LAN connection, name resolution uses the LAN's settings. If you change
the hotspot gateway from `10.42.0.1`, update the DNS entry to match.

## Override and recovery

Force hotspot mode until the flag is removed or the Pi reboots:

```bash
sudo touch /run/budenkiln-network/force-hotspot
```

This disconnects SSH over client Wi-Fi. Resume automatic selection with
`sudo rm -f /run/budenkiln-network/force-hotspot`. Associated hotspot clients still
prevent switching. Inspect status and logs with:

```bash
systemctl status budenkiln-network.service
journalctl -u budenkiln-network.service -u budenkiln-network-recovery.service
```

For manual NetworkManager changes, stop the policy and its watchdog first:

```bash
sudo systemctl stop budenkiln-network.service budenkiln-network-recovery.timer
```

Disable the main service with `systemctl disable --now` to leave selection entirely
to NetworkManager's saved autoconnect priorities. Do not enable the recovery timer
at boot; the policy arms it only during switches.

## Hotspot compatibility

Keep Protected Management Frames (PMF) explicitly **disabled** on the Zero 2 W.
Otherwise clients may see the hotspot but fail to connect due to a
[Pi Wi-Fi compatibility issue](https://github.com/raspberrypi/linux/issues/3619).
Check for `1 (disable)` and reconfigure:

```bash
nmcli -f 802-11-wireless-security.pmf connection show Hotspot
sudo nmcli connection modify Hotspot 802-11-wireless-security.pmf disable
```

The daemon enforces this setting; WPA2/AES remains enabled. Directed scanning was
verified on the Zero 2 W while the AP stayed on another channel, without dropping
connected clients. The superseded dhcpcd/hostapd snapshots and AP/client switching
scripts are available in Git history only.
