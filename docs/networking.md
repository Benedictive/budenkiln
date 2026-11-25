# Networking

`system/networking/manager.py` is a standalone standard-library daemon using
NetworkManager and `iw`. It is installed independently of the application venv.

## Policy

- Prefer a working saved client network at startup; otherwise start `Hotspot`.
  Allow 30 seconds for NetworkManager's initial autoconnect. Recheck link state
  after scanning and before switching so a scan error cannot interrupt a join.
- Only saved client profiles with autoconnect enabled are candidates. Higher
  priorities win; ties prefer more recently used profiles. Internet is not required.
- Preserve an AP with associated or authenticating clients. When idle, scan saved
  SSIDs every 30 seconds using directed scans without stopping the AP.
- A failed/timed-out scan leaves the AP up and delays retries by three minutes.
  An empty scan is not proof of absence; discovery is repeated.
- Bound each connection attempt to 20 seconds and a selection round to 60 seconds.
  Allow NetworkManager 30 seconds for an in-progress reconnect before fallback.
- Arm an independent 90-second watchdog before switching. On expiry, stop the
  policy service and restore the hotspot; activation can take another 30 seconds.
  Inspect logs before restarting the policy after watchdog recovery.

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
