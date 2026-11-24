#!/usr/bin/env python3
"""Root-only Pi staging test: private mock controller, copied DB, loopback HTTP."""
import concurrent.futures
import json
import os
from pathlib import Path
import pwd
import re
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def request(path, data=None):
    payload = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request("http://127.0.0.1:8081" + path, data=payload,
                                 headers={"Host": "budenkiln", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def ready():
    for _ in range(30):
        try:
            code, body = request("/health/ready")
            if code == 200:
                assert json.loads(body)["hardware"] == "mock"
                return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("Staging readiness failed")


def memory_kib(units):
    total = 0
    for unit in units:
        group = subprocess.check_output(["systemctl", "show", "-p", "ControlGroup", "--value", unit], text=True).strip()
        if not group:
            continue
        for pid in Path("/sys/fs/cgroup" + group, "cgroup.procs").read_text().split():
            for line in Path("/proc", pid, "smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    total += int(line.split()[1])
    return total


def main():
    if os.geteuid():
        raise SystemExit("Run with sudo on the Pi")
    release = Path(sys.argv[1]).resolve()
    assert release.parent == Path("/opt/budenkiln/releases") and (release / ".prepared").is_file()
    units = ["budenkiln-stage-controller", "budenkiln-stage-web", "budenkiln-stage-proxy"]
    for unit in units:
        if subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0:
            raise SystemExit(f"{unit} is already active")
    user = pwd.getpwnam("budenkiln-web")
    runtime = Path(tempfile.mkdtemp(prefix="budenkiln-stage-", dir="/run"))
    state = tempfile.TemporaryDirectory(prefix="budenkiln-stage-", dir="/var/lib")
    os.chown(state.name, user.pw_uid, user.pw_gid)
    database = Path(state.name, "db.sqlite3")
    values = dict(line.split("=", 1) for line in Path("/etc/budenkiln/web.env").read_text().splitlines() if line)
    source = Path(values.get("BUDENKILN_DATABASE", "/var/lib/budenkiln/db.sqlite3"))
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(database) as dst:
        src.backup(dst)
    os.chown(database, user.pw_uid, user.pw_gid)
    values.update(DJANGO_SETTINGS_MODULE="budenkiln.config.settings.production", BUDENKILN_DATABASE=str(database), BUDENKILN_STATIC_ROOT=str(release / "static"),
                  BUDENKILN_RPC_ENDPOINT="ipc:///run/budenkiln-stage-controller/controller.sock")
    envfile = runtime / "web.env"
    envfile.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
    envfile.chmod(0o600)
    config = (release / "deployment/nginx.conf").read_text()
    config = "\n".join(line for line in config.splitlines() if "listen 8000" not in line and "listen [::]" not in line)
    config = config.replace("listen 80", "listen 127.0.0.1:8081")
    config = config.replace("/run/nginx.pid", str(runtime / "nginx.pid"))
    config = config.replace("/opt/budenkiln/current/static/", str(release / "static") + "/")
    config = config.replace("/run/budenkiln-web/gunicorn.sock", "/run/budenkiln-stage-web/gunicorn.sock")
    # Nginx workers must traverse this directory to use their configuration paths.
    runtime.chmod(0o755)
    nginx = runtime / "nginx.conf"
    nginx.write_text(config)
    try:
        # These tests run against the installed wheel, not imports from the checkout.
        env = {**os.environ, **values, "DJANGO_SETTINGS_MODULE": "budenkiln.config.settings.development", "BUDENKILN_HARDWARE": "mock"}
        wheel = next(release.glob("budenkiln-*.whl"), None)
        if wheel is not None:
            env["BUDENKILN_WHEEL"] = str(wheel)
        repository = Path(__file__).resolve().parent.parent
        env.pop("PYTHONPATH", None)
        run(str(release / "venv/bin/budenkiln-manage"), "test", str(repository / "tests/web"),
            str(repository / "tests/packaging"), "--top-level-directory", str(repository), env=env, cwd="/tmp")
        run(str(release / "venv/bin/python"), "-m", "unittest", "discover", "-s",
            str(Path(__file__).resolve().parent.parent / "tests/controller"), "-v", env=env, cwd=str(Path(__file__).resolve().parent.parent))
        run("runuser", "-u", "budenkiln-web", "--", str(release / "venv/bin/budenkiln-manage"),
            "migrate", "--noinput", env={**os.environ, **values})
        run("systemd-run", "--quiet", "--unit=" + units[0], "--uid=budenkiln-web", "--gid=budenkiln-rpc",
            "--property=PrivateDevices=yes", "--property=NoNewPrivileges=yes",
            "--property=RuntimeDirectory=budenkiln-stage-controller", "--property=RuntimeDirectoryMode=0750",
            "--setenv=BUDENKILN_HARDWARE=mock", "--setenv=BUDENKILN_RPC_ENDPOINT=" + values["BUDENKILN_RPC_ENDPOINT"],
            "--setenv=BUDENKILN_CONTROLLER_LOCK=/run/budenkiln-stage-controller/lock",
            str(release / "venv/bin/python"), "-c",
            "from budenkiln.controller import service as h; s=h.KilnService(); "
            "s._controller._temperature_history={float(i):20.0 for i in range(28800)}; s.start()")
        run("systemd-run", "--quiet", "--unit=" + units[1], "--uid=budenkiln-web", "--gid=budenkiln-http",
            "--property=SupplementaryGroups=budenkiln-rpc", "--property=PrivateDevices=yes",
            "--property=RuntimeDirectory=budenkiln-stage-web", "--property=RuntimeDirectoryMode=0750",
            "--property=EnvironmentFile=" + str(envfile), str(release / "venv/bin/gunicorn"),
            "budenkiln.config.wsgi:application", "--workers=1", "--threads=2", "--worker-class=gthread",
            "--umask=0o007", "--no-control-socket", "--bind=unix:/run/budenkiln-stage-web/gunicorn.sock")
        run("systemd-run", "--quiet", "--unit=" + units[2], "/usr/sbin/nginx", "-c", str(nginx), "-g", "daemon off;")
        ready()
        code, page = request("/budenkiln/")
        assert code == 200
        for asset in re.findall(rb'src="([^"]+)"', page):
            assert request(asset.decode())[0] == 200, asset
        def sample(_):
            start = time.monotonic()
            assert request("/budenkiln/api/history")[0] == 200
            return (time.monotonic() - start) * 1000
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            timings = sorted(pool.map(sample, range(60)))
        solo = [sample(index) for index in range(5)]
        staged = memory_kib(units)
        name = "Staging " + str(time.time_ns())
        assert request("/budenkiln/api/curve", {"name": name})[0] == 201
        assert request("/budenkiln/api/curve/" + name.replace(" ", "%20") + "/point",
                       [{"time": 0, "temperature": 100}, {"time": 60, "temperature": 200}])[0] == 201
        controller_pid = subprocess.check_output(["systemctl", "show", "-p", "MainPID", "--value", units[0]], text=True)
        run("systemctl", "restart", units[1])
        ready()
        assert controller_pid == subprocess.check_output(["systemctl", "show", "-p", "MainPID", "--value", units[0]], text=True)
        run("systemctl", "stop", units[0])
        start = time.monotonic()
        assert request("/budenkiln/api/history")[0] == 503
        offline = time.monotonic() - start
        assert offline < 3
        assert request("/health/live")[0] == 200
        print(json.dumps({"history_samples": 28800, "staged_stack_pss_kib": staged,
                          "requests": len(timings), "median_ms": round(statistics.median(timings), 1),
                          "p95_ms": round(timings[56], 1), "controller_offline_seconds": round(offline, 2),
                          "single_client_median_ms": round(statistics.median(solo), 1),
                          "web_restart_preserved_controller": True}), flush=True)
    finally:
        subprocess.run(["systemctl", "stop", *units], capture_output=True)
        subprocess.run(["systemctl", "reset-failed", *units], capture_output=True)
        envfile.unlink(missing_ok=True)
        nginx.unlink(missing_ok=True)
        (runtime / "nginx.pid").unlink(missing_ok=True)
        runtime.rmdir()
        state.cleanup()


if __name__ == "__main__":
    main()
