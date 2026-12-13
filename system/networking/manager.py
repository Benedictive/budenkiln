#!/usr/bin/env python3
"""Start the kiln hotspot and look for saved Wi-Fi while it is idle."""

import argparse
from dataclasses import dataclass
import fcntl
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import time


LOG = logging.getLogger("budenkiln-network")
RECOVERY_TIMER = "budenkiln-network-recovery.timer"
SERVICE = "budenkiln-network.service"
IDLE_INTERVAL = 30
FAILED_SCAN_INTERVAL = 180
HOTSPOT_ACTIVATION_GRACE = 15


class NetworkError(RuntimeError):
    pass


@dataclass(frozen=True)
class Profile:
    uuid: str
    ssid: str
    priority: int
    timestamp: int


@dataclass(frozen=True)
class Status:
    uuid: str
    state: int

    @property
    def activating(self):
        return 40 <= self.state < 100


def scan_ssids(output):
    """Decode iw's escaped SSIDs, without mistaking other IE text for SSIDs."""
    found = set()
    for line in output.splitlines():
        if not line.startswith("\tSSID: "):
            continue
        value = line[len("\tSSID: "):]
        data = bytearray()
        pos = 0
        for match in re.finditer(r"\\x([0-9a-fA-F]{2})", value):
            data.extend(value[pos:match.start()].encode("utf-8"))
            data.append(int(match.group(1), 16))
            pos = match.end()
        data.extend(value[pos:].encode("utf-8"))
        found.add(data.decode("utf-8", errors="surrogateescape"))
    return found


class NetworkManager:
    def __init__(self, interface="wlan0", hotspot="Hotspot"):
        self.interface = interface
        self.hotspot = hotspot
        self.hotspot_uuid = ""

    def run(self, *args, timeout=10):
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, timeout=timeout,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise NetworkError(f"{args[0]} failed: {exc}") from exc
        if result.returncode:
            # Commands never include passwords, nor request secret output.
            raise NetworkError(f"{args[0]}: {result.stderr.strip() or result.stdout.strip()}")
        return result.stdout

    def values(self, fields, *args):
        return self.run("nmcli", "--escape", "no", "-g", fields, *args).splitlines()

    def prepare(self):
        values = self.values(
            "connection.uuid,802-11-wireless.mode,ipv4.method",
            "connection", "show", "id", self.hotspot,
        )
        if len(values) != 3 or values[1:] != ["ap", "shared"]:
            raise NetworkError("A saved AP profile with shared IPv4 is required")
        self.hotspot_uuid = values[0]
        self.run("nmcli", "connection", "modify", "uuid", self.hotspot_uuid,
                 "802-11-wireless-security.pmf", "disable")
        self.run("nmcli", "radio", "wifi", "on")

    def status(self):
        fields = self.run("nmcli", "--escape", "no", "-t", "-f",
                          "GENERAL.STATE,GENERAL.CON-UUID", "device", "show", self.interface)
        values = dict(line.split(":", 1) for line in fields.splitlines())
        return Status(values["GENERAL.CON-UUID"], int(values["GENERAL.STATE"].split()[0]))

    def profiles(self):
        result = []
        listing = self.run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show")
        for line in listing.splitlines():
            uuid, kind = line.split(":", 1)
            if kind != "802-11-wireless" or uuid == self.hotspot_uuid:
                continue
            values = self.values(
                "connection.interface-name,connection.autoconnect,"
                "connection.autoconnect-priority,connection.timestamp,"
                "802-11-wireless.mode,802-11-wireless.ssid",
                "connection", "show", "uuid", uuid,
            )
            if len(values) != 6:
                continue
            interface, automatic, priority, timestamp, mode, ssid = values
            if interface not in ("", "--", self.interface) or automatic != "yes":
                continue
            if mode not in ("", "--", "infrastructure") or not ssid:
                continue
            result.append(Profile(uuid, ssid, int(priority), int(timestamp or 0)))
        return sorted(result, key=lambda p: (-p.priority, -p.timestamp, p.uuid))

    def has_clients(self):
        # Include stations still authenticating. Failure to inspect is NOT "empty".
        output = self.run("iw", "dev", self.interface, "station", "dump", timeout=5)
        return any(line.startswith("Station ") for line in output.splitlines())

    def scan(self, ssid):
        # Directed, fresh scans were verified on the Zero 2 W while its AP stayed up.
        output = self.run("iw", "dev", self.interface, "scan", "flush", "ssid", ssid,
                          timeout=10)
        return ssid in scan_ssids(output)

    def activate(self, uuid, timeout=20):
        try:
            self.run("nmcli", "--wait", str(timeout), "connection", "up", "uuid", uuid,
                     "ifname", self.interface, timeout=timeout + 3)
            state = self.status()
            return state.uuid == uuid and state.state == 100
        except NetworkError as exc:
            LOG.warning("Activation of %s failed: %s", uuid, exc)
            return False

    def arm_recovery(self):
        # Installed timer is independent of this process and its service lifecycle.
        # Retrying failed operations must never postpone an existing deadline.
        state = self.run("systemctl", "show", "--property=SubState", "--value", RECOVERY_TIMER)
        if state.strip() == "waiting":
            return
        self.run("systemctl", "restart", RECOVERY_TIMER)
        self.run("systemctl", "is-active", "--quiet", RECOVERY_TIMER)

    def disarm_recovery(self):
        self.run("systemctl", "stop", RECOVERY_TIMER)


class NetworkPolicy:
    def __init__(self, backend, runtime, clock=time.monotonic):
        self.backend = backend
        self.clock = clock
        self.override = runtime / "force-hotspot"
        self.hotspot_started = runtime / "hotspot-started"
        self.idle_since = None
        self.scan_after = 0
        self.hotspot_activating_since = None
        self.reconnecting_since = None

    def is_hotspot(self, status):
        return status.state == 100 and status.uuid == self.backend.hotspot_uuid

    def waiting_for_hotspot(self, status):
        if status.uuid != self.backend.hotspot_uuid or not status.activating:
            self.hotspot_activating_since = None
            return False
        now = self.clock()
        if self.hotspot_activating_since is None:
            self.hotspot_activating_since = now
            LOG.info("Waiting for NetworkManager to finish starting the hotspot")
        return now - self.hotspot_activating_since < HOTSPOT_ACTIVATION_GRACE

    def restore_hotspot(self, *, force=False):
        # Also used after a failed switch, when the watchdog is already armed.
        backend = self.backend
        backend.arm_recovery()
        status = backend.status()
        if force:
            # NetworkManager can start the hotspot while we arm the watchdog.
            if self.waiting_for_hotspot(status):
                backend.disarm_recovery()
                return False
            if self.hotspot_activating_since is not None:
                LOG.warning("Hotspot activation stalled; retrying")
        # The hotspot may have stayed up, or a reconnect may have finished.
        keep_link = self.is_hotspot(status) or (status.state == 100 and not force)
        if not keep_link and not backend.activate(backend.hotspot_uuid):
            raise NetworkError("Hotspot activation failed; recovery timer remains armed")
        backend.disarm_recovery()
        self.idle_since = None
        self.reconnecting_since = None
        return True

    def switch(self, candidates):
        backend = self.backend
        backend.arm_recovery()
        deadline = self.clock() + 60
        attempted = False
        for profile in candidates:
            if self.override.exists() and not attempted:
                backend.disarm_recovery()
                return
            try:
                status = backend.status()
                if self.is_hotspot(status):
                    if backend.has_clients():
                        self.idle_since = None
                        backend.disarm_recovery()
                        return
                elif not attempted or status.state == 100:
                    # The link changed during discovery or a working connection
                    # appeared after an activation command reported failure.
                    backend.disarm_recovery()
                    return
            except NetworkError:
                if not attempted:
                    backend.disarm_recovery()
                raise
            remaining = int(deadline - self.clock())
            if remaining < 5:
                break
            attempted = True
            LOG.info("Trying saved Wi-Fi profile %s (%r)", profile.uuid, profile.ssid)
            if backend.activate(profile.uuid, timeout=min(20, remaining)):
                backend.disarm_recovery()
                LOG.info("Connected to %r", profile.ssid)
                return
        LOG.info("No candidate activation succeeded; checking fallback")
        self.restore_hotspot()

    def scan_hotspot(self):
        backend = self.backend
        profiles = backend.profiles()
        visible = set()
        for ssid in dict.fromkeys(profile.ssid for profile in profiles):
            if backend.has_clients():
                self.idle_since = None
                return
            try:
                if backend.scan(ssid):
                    visible.add(ssid)
            except NetworkError as exc:
                self.scan_after = self.clock() + FAILED_SCAN_INTERVAL
                LOG.warning("Scan failed; keeping hotspot available: %s", exc)
                return
        self.scan_after = self.clock() + IDLE_INTERVAL
        candidates = [profile for profile in profiles if profile.ssid in visible]
        if candidates:
            self.switch(candidates)

    def tick(self):
        backend = self.backend
        status = backend.status()
        ap = self.is_hotspot(status)
        forced = self.override.exists()
        first_start = not self.hotspot_started.exists()
        if not ap:
            self.idle_since = None
        if not ap and (first_start or forced):
            if self.waiting_for_hotspot(status) or not self.restore_hotspot(force=True):
                return
            ap = True
        self.hotspot_activating_since = None
        # /run survives service restarts and is cleared by a reboot.
        if first_start:
            self.hotspot_started.touch()
            LOG.info("Startup hotspot is ready")
        if forced:
            self.idle_since = None
            return

        if ap:
            self.reconnecting_since = None
            if backend.has_clients():
                self.idle_since = None
                return
            now = self.clock()
            if self.idle_since is None:
                self.idle_since = now
            if now >= max(self.idle_since + IDLE_INTERVAL, self.scan_after):
                self.scan_hotspot()
            return

        if status.state == 100:
            # A local connection is useful even without Internet access.
            self.reconnecting_since = None
            return
        if status.activating or status.state == 110:
            if self.reconnecting_since is None:
                self.reconnecting_since = self.clock()
            if self.clock() - self.reconnecting_since < 30:
                return
        self.restore_hotspot()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    backend = NetworkManager(os.environ.get("WIFI_INTERFACE", "wlan0"),
                             os.environ.get("WIFI_HOTSPOT", "Hotspot"))
    if args.recover:
        # Stop the policy before recovery so it cannot compete with the watchdog.
        backend.run("systemctl", "stop", SERVICE, timeout=20)
        backend.prepare()
        if not backend.activate(backend.hotspot_uuid, timeout=30):
            raise NetworkError("Independent hotspot recovery failed")
        LOG.warning("Watchdog restored hotspot; inspect logs before restarting %s", SERVICE)
        return
    runtime = Path("/run/budenkiln-network")
    runtime.mkdir(mode=0o755, parents=True, exist_ok=True)
    with (runtime / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backend.prepare()
        policy = NetworkPolicy(backend, runtime)
        def stop(*_):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, stop)
        while True:
            try:
                policy.tick()
            except NetworkError:
                LOG.exception("Network selection failed; retrying without dropping the current link")
            time.sleep(5)


if __name__ == "__main__":
    main()
