# Budenkiln

Web-enabled hardening and tempering kiln for the forge.

## Requirements
SPI:  
On RasPi:  
`sudo raspi-config`  
select: interfacing options > SPI > enable  
Python dependencies:  
`RPi.GPIO` has to be installed separately via the package manager.
`sudo apt-get install python3-rpi.gpio`
See requirements.txt, or:  
`pip install -r requirements.txt`
The core dependencies are:
- django - Hosting the web-interface
- djangorestframework - Providing web-interface API
- pyzmq - IPC between server and controller
- RPi.GPIO
- Adafruit-Blinka - Provides circuitpython environment for embedded capability
- adafruit-circuitpython-max31855 - Lib for talking to the max31855 chip

Note:  
Sometimes Adafruit misidentifies the device for some reason. In that case, try
`pip install --upgrade --force-reinstall adafruit-blinka Adafruit-PlatformDetect`
to force the newest version of Adafruit-PlatformDetect.

## Networking

`budenkiln-network.service` prefers saved WiFi networks and falls back to the
`budenkiln` hotspot. With no hotspot clients connected, it checks every 30 seconds
without stopping the AP; scan failures delay retries by three minutes. Connected
clients prevent switching. An independent 90-second watchdog restores the hotspot
and stops the networking service if a switch stalls.

On the deployed Pi, open [budenkiln](http://budenkiln) on the local network,
or [10.42.0.1](http://10.42.0.1) when connected to its hotspot. Port 8000 also works.

### Setup

Requires system Python 3, NetworkManager, `iw` and systemd. Save system-wide WiFi
credentials with `sudo nmtui`, including an AP profile named `Hotspot` with shared
IPv4. From the repository root on the Pi, configure priorities and install:

```bash
sudo nmcli connection modify "<saved-client-profile>" connection.autoconnect yes connection.autoconnect-priority 100
sudo nmcli connection modify Hotspot connection.autoconnect yes connection.autoconnect-priority -999 802-11-wireless-security.pmf disable
sudo bash ServiceSetup/install-network.sh
sudo systemctl enable --now budenkiln-network.service
```

Repeat the client-profile command for each desired network; higher priorities win.
Profiles with autoconnect disabled are excluded. Interface and hotspot profile
names can be changed in `/etc/default/budenkiln-network`.

### Manual control

- Force hotspot mode: `sudo touch /run/budenkiln-network/force-hotspot`
- Resume automatic selection: `sudo rm -f /run/budenkiln-network/force-hotspot`

Forcing hotspot mode disconnects SSH over client WiFi. The override also clears
on reboot. Check status and logs with:

```bash
systemctl status budenkiln-network.service
journalctl -u budenkiln-network.service -u budenkiln-network-recovery.service
```

After watchdog recovery, inspect the logs and restart `budenkiln-network.service`.
Stop the service and its recovery timer before using legacy WiFi switching scripts.
See [detailed setup and recovery instructions](ServiceSetup/networking.txt).

### Hotspot compatibility

Keep Protected Management Frames (PMF) explicitly **disabled**, rather than at the
default: clients may see the hotspot but fail to connect due to a
[Pi WiFi compatibility issue](https://github.com/raspberrypi/linux/issues/3619).
Check for `1 (disable)` and reconfigure if needed:

```bash
nmcli -f 802-11-wireless-security.pmf connection show Hotspot
sudo nmcli connection modify Hotspot 802-11-wireless-security.pmf disable
```

The service enforces this setting; WPA2/AES remains enabled.

## Using python venv
Create the virtual environment:  
`python3 -m venv .pyvenv`  
Environment names other than `.pyvenv` are possible, but are not yet covered by `.gitignore`.  
Activate the venv (linux - command will vary based on OS):  
`source .pyvenv/bin/activate`  
Then work like normal (i.e. pip install)  
Deactivate the venv:  
`deactivate`

## Django
For production, use Nginx and Gunicorn with separate web/controller services.
See [packaging, installation and recovery](ServiceSetup/server.txt).
The production site is available on ports 80 and 8000; restarting the web service
does not interrupt the hardware controller.

For local development, use `bash start.sh` (mock hardware by default), or start
only Django with `python3 kiln/manage.py runserver`.

Setup Database:  
`python3 .\manage.py makemigrations budenkiln` (if required)  
`python3 .\manage.py migrate`

## Remote RasPi Development (VS Code)
1. Install `Remote - SSH` extension
2. Install `Python/Pylance` extension on remote host  
(open extension explorer, should show "Install in SSH: \<Host IP>")  

## Local Development without RasPi
Hardware IO for the RasPi has been abstracted to allow for development on regular desktops.  
Use `BUDENKILN_HARDWARE=mock` (the development default); production explicitly sets
`BUDENKILN_HARDWARE=real`.
This will generate fake sensor input and void GPIO output.  
Otherwise works as usual, though the start script `start.sh` only works in the appropriate shell as expected.  

## Systemd for Autostart
The production installer enables `budenkiln-web.service`,
`budenkiln-controller.service` and Nginx at boot. The older combined
`budenkiln.service`/`start.sh` launcher is retained for development and rollback.

## TODO
- watchdog ?
