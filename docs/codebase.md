# Codebase

Budenkiln has three independent runtime concerns: a Django website/API, a hardware
controller, and an OS networking manager. Production supervises them separately.

```mermaid
flowchart LR
    Browser --> Nginx
    Nginx -->|Static files| Assets
    Nginx -->|Pages and API| Django[Gunicorn / Django]
    Django -->|Private JSON RPC| Controller
    Controller --> Sensor[MAX31855]
    Controller --> Heater[Heater relay]
    Network[Networking manager] --> NM[NetworkManager / iw]
```

## Source map

| Location | Responsibility |
| --- | --- |
| `src/budenkiln/config/` | Django URL routing, WSGI and environment-specific settings |
| `src/budenkiln/web/` | Models, serializers, views, Django admin, migrations and UI assets |
| `src/budenkiln/cli.py` | Installed `budenkiln-manage` command |
| `src/budenkiln/ipc.py` | Bounded, per-request ZMQ client and RPC errors |
| `src/budenkiln/controller/service.py` | Process entry point, singleton lock, signals and thread supervision |
| `src/budenkiln/controller/loop.py` | Temperature interpolation, relay control and history |
| `src/budenkiln/controller/rpc_server.py` | Controller-owned JSON request server |
| `src/budenkiln/hardware/` | Real Raspberry Pi adapter and mock adapter |
| `system/networking/manager.py` | Standalone, standard-library Wi-Fi selection daemon |
| `deploy/` | systemd units, Nginx template and configuration examples |
| `scripts/` | Development, installation and privileged on-Pi verification helpers |
| `tests/` | Web, controller, networking and packaging/configuration regression tests |

The application wheel includes only `src/budenkiln/`. The networking daemon is
installed separately with the OS configuration so it can restore access even if
an application release or virtual environment is broken.

## Web and data flow

`budenkiln.config.settings.base` contains common settings; `development` provides
local SQLite/mock-friendly defaults; `production` requires an external secret,
explicit hosts, a state database and collected static assets.

1. `GET /budenkiln/` renders the chart UI. Local JavaScript, including vendored
   Chart.js, makes it usable without internet access.
2. `POST /budenkiln/api/curve` creates a named `TemperatureCurve`.
3. `POST /budenkiln/api/curve/<name>/point` validates points, replaces their saved
   rows in a transaction, then sends the curve to the controller.
4. The controller queues the new curve and begins it on the next loop iteration.
5. JavaScript polls `GET /budenkiln/api/history` every second for the full history.
6. `POST /budenkiln/api/shutdown` stops the controller and requests heater-off.

`TemperaturePoint` stores elapsed seconds and temperature in degrees Celsius.
`Kiln` is an existing model retained with its migration history. The Django app
has Python name `budenkiln.web` but explicitly retains label `budenkiln`, keeping
`budenkiln_*` tables, content types and migration identities stable.

SQLite stores programs and Django state; the active curve, elapsed time and
measured history live in controller memory. Restarting the controller begins
idle; it does not resume a saved program. Production data lives outside releases
in `/var/lib/budenkiln/db.sqlite3`.

## Controller and hardware

The process owns a control thread and an RPC thread. A one-second loop reads the
probe only after a curve has been set, interpolates between surrounding points,
and switches heating outside a band of plus/minus 1% of the target temperature.
After the final point it maintains that target until shutdown or replacement.
Elapsed time currently uses `time.time()`; this layout change preserves that
behavior. Short thermocouple `RuntimeError` runs are tolerated; after more than
60 consecutive failures the loop requests heater-off and raises.

The service monitors both threads, requests heater-off on shutdown, and exits
unsuccessfully if a thread fails. systemd can then restart it into the idle state.
A history lock protects snapshots; a relay lock prevents a shutdown request from
racing with a heating-on command.

Hardware modules are imported lazily when the controller is constructed:

- `hardware.raspberry_pi.HardwareInterface` uses Blinka/digitalio and the MAX31855
  driver. SPI uses `board.SPI()` with `board.CE0` chip select; heater commands use
  `board.D15` (BCM GPIO 15).
- `hardware.mock.MockInterface` reports 10°C and discards relay writes.
- `BUDENKILN_HARDWARE` selects `mock` (development default) or `real` (production).

Web processes do not initialize hardware or receive GPIO device permissions.

## IPC and supervision

The client sends `[command, content]` as JSON; replies are
`{"ok": true, "result": ...}` or `{"ok": false, "error": ...}`.
The allowlist is `set_curve`, `get_temp_history`, `shutdown_kiln`, and `status`.
JSON converts curve timestamp keys to strings; the service validates and
normalizes them back to integer seconds.

Production uses `/run/budenkiln-controller/controller.sock`, restricted to the
controller/web RPC group. Development uses an isolated temporary socket through
`scripts/dev.sh`. Requests have a two-second deadline and are never retried
because a timed-out command may already have executed. Web views return HTTP 503
for controller failures.

`/health/live` checks Django; `/health/ready` also checks controller-thread
liveness and hardware mode. Readiness does not sample the temperature probe.
Nginx, the web service, controller service and networking service have independent
lifecycles. See [operations](operations.md) and [networking](networking.md).

## Packaging and layout compatibility

`pyproject.toml` declares compatible direct dependencies and discovers packages
under `src/`; `requirements/` pins the deployed environments. A wheel carries the
Django migrations, templates and static assets as package data.

Version 0.3 moves modules without changing database schema, browser/API URLs,
service names, installed OS paths, wire format or control-loop calculations.
The deployment helper migrates the persisted Django settings module during
activation, preserving other configuration. Old releases remain usable through
configuration/database rollback; see [deployment](deployment.md).
