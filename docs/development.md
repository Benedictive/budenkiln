# Development

Use Linux and Python 3.13 to match the deployed Pi and its native dependency
wheels. The application and tests can run with mock hardware on a regular PC.

## Environment

From the repository root:

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements/web.txt
pip install --no-deps -e .
```

The editable install exposes the `src/` package and installed CLI commands. Real
hardware dependencies are separate in `requirements/hardware.txt`;
`requirements/pi.txt` includes both sets. Dependency versions are unchanged by
the repository reorganization.

## Run with mock hardware

```bash
bash scripts/dev.sh
```

This migrates the development database and starts Django on `0.0.0.0:8000` plus
an isolated mock controller. It forces mock mode and temporary IPC/lock paths,
ignores an inherited production database setting, and stops both process groups
on exit. Change the bind address with `BUDENKILN_DEV_BIND` and the development
database with `BUDENKILN_DEV_DATABASE`.

The default database is `./db.sqlite3`. An existing `kiln/db.sqlite3` from an older
checkout is used if present, preserving local development data. To move it, stop
local processes and move that file to `./db.sqlite3`; no source file belongs in
the old `kiln/` directory anymore. Ignored environments/caches are user-owned
local files and are not removed by the reorganization.

For Django alone, use `budenkiln-manage runserver`; controller API requests then
require a separately running mock controller. `budenkiln-manage` defaults to
`budenkiln.config.settings.development`.

## Tests and builds

```bash
BUDENKILN_HARDWARE=mock budenkiln-manage test tests
budenkiln-manage makemigrations --check --dry-run
python -m build
```

Install `build` if needed. The default build creates a source distribution and
builds the wheel from that clean source tree, avoiding stale modules from an older
`build/` cache. Include the wheel artifact checks after building:

```bash
BUDENKILN_WHEEL="$PWD/dist/budenkiln-0.3.0-py3-none-any.whl" budenkiln-manage test tests.packaging
``` The test suite uses fake network commands, mock
hardware and temporary local IPC sockets; it never needs a Pi or physical GPIO.
The controller integration tests require local Unix-socket access. The pure
networking policy tests also run without Django:

```bash
python3 -m unittest discover -s tests/networking -v
```

Run the suite against an installed wheel outside the checkout as well as an
editable install. `src/` prevents the checkout from accidentally supplying an
unpackaged application module. The same external `tests/` tree can be passed to
Django with `--top-level-directory /path/to/repository` from a temporary directory.

Keep the app label `budenkiln` and existing migration files stable. Structural
changes should report no new migrations. Privileged on-Pi staging checks are
explicitly separate: [deployment](deployment.md).
