# Budenkiln

Web controls and a Raspberry Pi controller for an electric hardening and tempering
kiln. Lets you configure arbitrary temperature curves which the kiln will follow by switchin the heater.

## Using the kiln

Open [budenkiln](http://budenkiln) on the local network, or
[10.42.0.1](http://10.42.0.1) when connected to its hotspot. Port 8000 also works.
Nginx/Gunicorn serve the UI and API independently of the hardware controller.

The networking service prefers saved networks and falls back to a hotspot if none are available.
It checks for known networks every 30 seconds when no hotspot clients are
connected; This allows for network connected uses in a maintenance or dev environment,
while also allowing for usage outside any existing networking.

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
