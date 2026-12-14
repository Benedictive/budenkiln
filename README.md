# Budenkiln

Web controls and a Raspberry Pi controller for an electric hardening and tempering
kiln. Lets you configure arbitrary temperature curves which the kiln will follow by switchin the heater.

## Using the kiln

Join the `budenkiln` hotspot and open [http://budenkiln](http://budenkiln).
If the name does not resolve, open [10.42.0.1](http://10.42.0.1). On a shared
LAN, use [budenkiln.local](http://budenkiln.local) or the name provided by the LAN.
Port 8000 also works.
Nginx/Gunicorn serve the UI and API independently of the hardware controller.

The kiln starts its hotspot on boot. After 30 seconds without a hotspot client,
it checks for saved Wi-Fi networks for maintenance or development. See the
[networking policy](docs/networking.md#policy).

## Local development

Use Python 3.13 to match the Pi. Mock hardware requires only the web dependencies:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements/web.txt
pip install --no-deps -e .
bash scripts/dev.sh
```

The development launcher uses an isolated mock controller and cleans up both
processes on exit. See [development and tests](docs/development.md).

## Documentation

- [Codebase and architecture](docs/codebase.md)
- [Production deployment](docs/deployment.md)
- [Networking and hotspot compatibility](docs/networking.md)
- [Operations, configuration and recovery](docs/operations.md)
- [Documentation index](docs/README.md)

Application code lives in `src/budenkiln/`; standalone OS networking logic in
`system/networking/`; service definitions/configuration in `deploy/`; executable
helpers in `scripts/`; and tests in `tests/`.
