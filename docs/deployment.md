# Production deployment

Nginx serves ports 80/8000 and static assets. Gunicorn uses one worker and two
threads; the hardware controller runs in its own service. Networking is
independent. See [operations](operations.md) for paths and service commands.

## Prepare a release

Build the source distribution and wheel with `python -m build`. Transfer it along with `scripts/`,
`deploy/`, `requirements/`, and `tests/` to the Pi. To run only the networking
installer, also transfer `system/`.

The Pi needs a `budenkiln` user with hardware access, SPI enabled through
`sudo raspi-config`, and these OS prerequisites:

```bash
sudo apt-get install nginx-light python3-venv python3-dev python3-rpi.gpio build-essential
sudo bash scripts/install-server.sh prepare dist/budenkiln-0.3.0-py3-none-any.whl
```

Preparation creates a versioned release under `/opt/budenkiln/releases/`, installs
pinned dependencies, collects static assets and checks deployment settings. Its
virtual environment includes OS site packages for the Pi's GPIO bindings. The
wheel, dependency locks and installed version list are retained in the release.

Candidate launchers, units and proxy configuration stay under that release's
`deployment/` directory. Preparing 0.3 while 0.2 is running does not replace the
active launcher, service files, Nginx configuration or settings module. Existing
secrets, allowed hosts and database paths are preserved. New installations get
generated configuration under `/etc/budenkiln/`.

## Validate and activate

Run the optional privileged staging check on the Pi:

```bash
sudo python3 scripts/check-release.py /opt/budenkiln/releases/<release>
```

It copies the configured database, uses private mock hardware with device access
blocked, and tests the installed wheel behind Nginx on loopback port 8081. The
external tests are loaded from the transferred repository; application imports
come from the wheel. The check covers assets, concurrent polling, long history,
controller outages and controller PID stability across web restarts.

Confirm the real kiln is idle before activating:

```bash
sudo bash scripts/install-server.sh activate /opt/budenkiln/releases/<release> --idle-confirmed
```

Activation stops the services, backs up SQLite and managed configuration, installs
the candidate configuration, migrates the database, then starts and checks the
production services. A failure attempts to restore the previous configuration,
release and database. Backups remain in `/var/backups/budenkiln-server-<timestamp>`.
The old combined service is supported only as a rollback source for legacy
installations; its files are no longer part of this repository.

For an initial legacy database import, the default source is
`/home/budenkiln/budenkiln/kiln/db.sqlite3`; override it with `LEGACY_DATABASE`.
Once present, `/var/lib/budenkiln/db.sqlite3` is the authoritative state database.

## Layout migration from 0.2

The Python project is now `budenkiln.config`; its settings module is
`budenkiln.config.settings.production`. The installer updates a persisted
`DJANGO_SETTINGS_MODULE=kiln.production` only during activation, with a snapshot
for rollback. Other values, including the secret, hosts, database and RPC paths,
are preserved. Custom settings modules require an explicit migration rather than
being silently overwritten.

The Django app moves to `budenkiln.web` with label `budenkiln`. Its original
migrations and table names remain intact; no schema migration is expected from
the layout change. Service names, CLI commands, socket paths, API URLs and
`/opt`, `/etc`, `/var/lib` locations remain stable.

## Access policy and measurements

The deployment retains local HTTP and the existing unauthenticated controls.
Login, TLS and internet exposure need their own design. The expected
`check --deploy` warnings concern HTTPS/HSTS and secure cookies; production debug
is disabled, the secret is private and hosts are explicit.

The previous 0.2 stack on the Zero 2 W used about 76 MiB proportional resident
memory at idle. A mock eight-hour history used about 96 MiB: four concurrent
full-history requests had 912 ms median / 948 ms p95 latency; single-client median
was 281 ms. Empty-history median was 34 ms. Full-history polling remains an
optimization target. These are baseline measurements, not a real heating test.
