#!/usr/bin/env python3
"""Select saved Wi-Fi networks or a fallback AP using NetworkManager and iw."""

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
    def __init__(self, backend, override, clock=time.monotonic,
                 scan_interval=30, failed_scan_interval=180, startup_grace=30):
        self.backend = backend
        self.override = override
        self.clock = clock
        self.scan_interval = scan_interval
        self.failed_scan_interval = failed_scan_interval
        self.next_scan = 0
        self.pending_since = None
        self.startup_until = self.clock() + startup_grace

    def client_has_priority(self, status):
        ap = status.uuid == self.backend.hotspot_uuid and status.state == 100
        if status.state == 100 and not ap:
            self.pending_since = None
            return True
        if 40 <= status.state < 100 or status.state == 110:
            if self.pending_since is None:
                self.pending_since = self.clock()
            return self.clock() - self.pending_since < 30
        self.pending_since = None
        return False

    def restore_hotspot(self, force=False):
        if not force:
            # Arming the watchdog also takes time: check again immediately before
            # replacing the link, rather than using tick's earlier snapshot.
            status = self.backend.status()
            ap = status.uuid == self.backend.hotspot_uuid and status.state == 100
            if self.client_has_priority(status) or (ap and self.backend.has_clients()):
                self.backend.disarm_recovery()
                return
        if not self.backend.activate(self.backend.hotspot_uuid):
            # Keep the independent timer armed if immediate recovery fails.
            raise NetworkError("Hotspot activation failed; recovery timer remains armed")
        self.backend.disarm_recovery()

    def switch(self, profiles):
        # One bounded selection round; leave headroom under the 90-second watchdog.
        self.backend.arm_recovery()
        deadline = self.clock() + 60
        attempted = False
        for profile in profiles:
            remaining = int(deadline - self.clock())
            if remaining < 5:
                break
            # A station may join while the watchdog is being armed, too.
            try:
                status = self.backend.status()
                if self.client_has_priority(status):
                    self.backend.disarm_recovery()
                    return
                if status.uuid == self.backend.hotspot_uuid and status.state == 100:
                    if self.backend.has_clients():
                        self.backend.disarm_recovery()
                        return
            except NetworkError:
                if not attempted:
                    # No link change occurred: do not leave a watchdog that could
                    # later interrupt clients just because station inspection failed.
                    self.backend.disarm_recovery()
                raise
            LOG.info("Trying saved Wi-Fi profile %s (%r)", profile.uuid, profile.ssid)
            attempted = True
            if self.backend.activate(profile.uuid, timeout=min(20, remaining)):
                self.backend.disarm_recovery()
                LOG.info("Connected to %r", profile.ssid)
                return
        LOG.info("No candidate connected; restoring hotspot")
        self.restore_hotspot()

    def tick(self):
        backend = self.backend
        status = backend.status()
        ap = status.uuid == backend.hotspot_uuid and status.state == 100
        if self.override.exists():
            if not ap:
                backend.arm_recovery()
                self.restore_hotspot(force=True)
            return
        if self.client_has_priority(status):
            return
        if 40 <= status.state < 100 or status.state == 110:
            backend.arm_recovery()
            self.restore_hotspot()
            self.pending_since = None
            return
        # NetworkManager starts asynchronously, even after its service is active.
        # Give its initial scan/autoconnect a chance before competing with it.
        if self.clock() < self.startup_until:
            return
        if ap and backend.has_clients():
            # Wait a full interval after the last observed client, avoiding a flap.
            self.next_scan = self.clock() + self.scan_interval
            return
        if self.clock() < self.next_scan:
            if not ap:
                backend.arm_recovery()
                self.restore_hotspot()
            return
        profiles = backend.profiles()
        visible = set()
        failed_scan = False
        for ssid in dict.fromkeys(profile.ssid for profile in profiles):
            if ap and backend.has_clients():
                self.next_scan = self.clock() + self.scan_interval
                return
            try:
                if backend.scan(ssid):
                    visible.add(ssid)
            except NetworkError as exc:
                LOG.warning("Scan failed; keeping hotspot available: %s", exc)
                failed_scan = True
                break
        delay = self.failed_scan_interval if failed_scan else self.scan_interval
        self.next_scan = self.clock() + delay
        # Scanning/profile lookup can race NetworkManager's own autoconnect.
        # In particular, EAGAIN can mean a connection is already being made.
        status = backend.status()
        ap = status.uuid == backend.hotspot_uuid and status.state == 100
        if self.client_has_priority(status):
            return
        # A hotspot client may also have joined during the scan.
        if ap and backend.has_clients():
            return
        candidates = [profile for profile in profiles if profile.ssid in visible]
        if candidates:
            self.switch(candidates)
            self.next_scan = self.clock() + delay
        elif not ap:
            backend.arm_recovery()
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
        policy = NetworkPolicy(backend, runtime / "force-hotspot")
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
