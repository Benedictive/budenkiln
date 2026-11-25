"""Policy and failure tests; no network access or root privileges required."""

import unittest
from unittest.mock import patch

from system.networking.manager import NetworkError, NetworkManager, NetworkPolicy, Profile, Status, scan_ssids


CLIENT = Profile("client", "Saved network", 100, 1)
OTHER = Profile("other", "Other network", 0, 2)


class Clock:
    now = 0

    def __call__(self):
        return self.now


class Backend:
    hotspot_uuid = "ap"

    def __init__(self, clock):
        self.clock = clock
        self.current = Status("ap", 100)
        self.saved = [CLIENT]
        self.clients = False
        self.scan_error = False
        self.join_during_scan = False
        self.visible = {CLIENT.ssid}
        self.successful = {"ap", "client"}
        self.calls = []
        self.armed = False

    def status(self):
        return self.current

    def profiles(self):
        return self.saved

    def has_clients(self):
        return self.clients

    def scan(self, ssid):
        self.calls.append(("scan", ssid))
        if self.scan_error:
            raise NetworkError("Scan unavailable")
        if self.join_during_scan:
            self.clients = True
        return ssid in self.visible

    def arm_recovery(self):
        self.calls.append(("arm",))
        self.armed = True

    def disarm_recovery(self):
        self.calls.append(("disarm",))
        self.armed = False

    def activate(self, uuid, timeout=20):
        self.calls.append(("activate", uuid))
        self.clock.now += timeout
        if uuid in self.successful:
            self.current = Status(uuid, 100)
            return True
        return False


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.backend = Backend(self.clock)
        self.override = unittest.mock.Mock()
        self.override.exists.return_value = False
        self.policy = NetworkPolicy(self.backend, self.override, self.clock, startup_grace=0)

    def test_startup_grace_leaves_time_for_networkmanager_autoconnect(self):
        self.backend.current = Status("--", 30)
        self.policy = NetworkPolicy(self.backend, self.override, self.clock)
        for second in (0, 5, 29):
            self.clock.now = second
            self.policy.tick()
        self.assertEqual(self.backend.calls, [])
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "client")

    def test_startup_grace_still_falls_back_when_no_network_is_available(self):
        self.backend.current = Status("--", 30)
        self.backend.visible.clear()
        self.policy = NetworkPolicy(self.backend, self.override, self.clock)
        self.policy.tick()
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_startup_grace_also_avoids_scanning_a_newly_started_hotspot(self):
        self.policy = NetworkPolicy(self.backend, self.override, self.clock)
        for second in (0, 5, 29):
            self.clock.now = second
            self.policy.tick()
        self.assertEqual(self.backend.calls, [])
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "client")

    def test_autoconnect_during_scan_is_not_interrupted(self):
        for scan_fails in (False, True):
            for state in (60, 100):
                with self.subTest(scan_fails=scan_fails, state=state):
                    self.setUp()
                    self.backend.current = Status("--", 30)

                    def scan(ssid):
                        self.backend.current = Status("client", state)
                        if scan_fails:
                            raise NetworkError("Resource temporarily unavailable (-11)")
                        return True

                    with patch.object(self.backend, "scan", side_effect=scan):
                        self.policy.tick()
                    self.assertEqual(self.backend.current, Status("client", state))
                    self.assertEqual(self.backend.calls, [])
                    # The scan retry delay must not force AP mode on the next tick.
                    self.clock.now = 5
                    self.policy.tick()
                    self.assertEqual(self.backend.calls, [])

    def test_autoconnect_started_during_scan_remains_bounded(self):
        self.backend.current = Status("--", 30)

        def scan(ssid):
            self.backend.current = Status("client", 60)
            raise NetworkError("Resource temporarily unavailable (-11)")

        with patch.object(self.backend, "scan", side_effect=scan):
            self.policy.tick()
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_autoconnect_during_watchdog_arming_prevents_switch(self):
        original = self.backend.arm_recovery

        def arm_and_connect():
            original()
            self.backend.current = Status("client", 100)

        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_connect):
            self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "client")
        self.assertFalse(self.backend.armed)
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_autoconnect_during_watchdog_arming_prevents_fallback(self):
        self.backend.current = Status("--", 30)
        self.backend.visible.clear()
        original = self.backend.arm_recovery

        def arm_and_connect():
            original()
            self.backend.current = Status("client", 60)

        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_connect):
            self.policy.tick()
        self.assertEqual(self.backend.current, Status("client", 60))
        self.assertFalse(self.backend.armed)
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_boot_connects_visible_saved_profile_with_watchdog(self):
        self.backend.current = Status("--", 30)
        self.policy.tick()
        self.assertEqual(self.backend.calls, [
            ("scan", CLIENT.ssid), ("arm",), ("activate", "client"), ("disarm",)])

    def test_boot_without_visible_network_starts_hotspot(self):
        self.backend.current = Status("--", 30)
        self.backend.visible.clear()
        self.policy.tick()
        self.assertEqual(self.backend.current, Status("ap", 100))
        self.assertFalse(self.backend.armed)

    def test_connected_client_needs_no_internet_check_or_scan(self):
        self.backend.current = Status("client", 100)
        self.policy.tick()
        self.assertEqual(self.backend.calls, [])

    def test_hotspot_clients_prevent_scan_and_switch(self):
        self.backend.clients = True
        self.policy.tick()
        self.assertEqual(self.backend.calls, [])
        self.backend.clients = False
        self.clock.now = 29
        self.policy.tick()
        self.assertEqual(self.backend.calls, [])
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "client")

    def test_client_arriving_during_scan_prevents_switch(self):
        self.backend.join_during_scan = True
        self.policy.tick()
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)])
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_station_inspection_failure_does_not_drop_hotspot(self):
        with patch.object(self.backend, "has_clients", side_effect=NetworkError("iw failed")):
            with self.assertRaises(NetworkError):
                self.policy.tick()
        self.assertEqual(self.backend.calls, [])

    def test_client_arriving_while_watchdog_arms_prevents_switch(self):
        original = self.backend.arm_recovery

        def arm_and_join():
            original()
            self.backend.clients = True

        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_join):
            self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertNotIn(("activate", "client"), self.backend.calls)
        self.assertFalse(self.backend.armed)

    def test_failed_watchdog_setup_prevents_activation(self):
        with patch.object(self.backend, "arm_recovery", side_effect=NetworkError("timer failed")):
            with self.assertRaises(NetworkError):
                self.policy.tick()
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_inspection_failure_after_arming_does_not_leave_stray_watchdog(self):
        with patch.object(self.backend, "has_clients", side_effect=[
                False, False, False, NetworkError("station inspection failed")]):
            with self.assertRaises(NetworkError):
                self.policy.tick()
        self.assertFalse(self.backend.armed)
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_idle_hotspot_scans_every_30_seconds_without_dropping_ap(self):
        self.backend.visible.clear()
        for second in (0, 5, 15, 29, 30):
            self.clock.now = second
            self.policy.tick()
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)] * 2)

    def test_failed_scan_retries_after_three_minutes_without_dropping_ap(self):
        self.backend.scan_error = True
        for second in (0, 30, 179, 180):
            self.clock.now = second
            self.policy.tick()
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)] * 2)

    def test_failed_client_activation_restores_hotspot(self):
        self.backend.successful = {"ap"}
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertFalse(self.backend.armed)
        self.assertEqual(self.backend.calls[-3:], [
            ("activate", "client"), ("activate", "ap"), ("disarm",)])

    def test_failed_hotspot_recovery_leaves_watchdog_armed(self):
        self.backend.successful.clear()
        with self.assertRaises(NetworkError):
            self.policy.tick()
        self.assertTrue(self.backend.armed)
        self.assertNotIn(("disarm",), self.backend.calls)

    def test_connection_attempts_are_bounded(self):
        self.backend.saved = [Profile(str(n), CLIENT.ssid, 0, 0) for n in range(8)]
        self.backend.successful = {"ap"}
        self.policy.tick()
        self.assertEqual([c for c in self.backend.calls if c[0] == "activate"], [
            ("activate", "0"), ("activate", "1"), ("activate", "2"), ("activate", "ap")])

    def test_stalled_networkmanager_activation_falls_back(self):
        self.backend.current = Status("client", 60)
        self.policy.tick()
        self.clock.now = 30
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_override_keeps_hotspot_without_scanning(self):
        self.override.exists.return_value = True
        self.policy.tick()
        self.assertEqual(self.backend.calls, [])
        self.backend.current = Status("client", 100)
        self.policy.tick()
        self.assertEqual(self.backend.current.uuid, "ap")


class AdapterTests(unittest.TestCase):
    def test_escaped_unicode_and_punctuation_in_scan_ssids(self):
        self.assertEqual(scan_ssids(
            "BSS 00:00:00:00:00:00\n\tSSID: Saved: network\\x5cname\n"
            "\tSSID: Caf\\xc3\\xa9\n\tother: SSID: fake\n"),
            {"Saved: network\\name", "Café"})

    def test_profile_filtering_and_priority_order(self):
        backend = NetworkManager()
        backend.hotspot_uuid = "ap"
        rows = {
            "low": ["wlan0", "yes", "0", "20", "infrastructure", "Low"],
            "high": ["", "yes", "100", "10", "infrastructure", "High"],
            "recent": ["", "yes", "100", "30", "infrastructure", "Recent"],
            "disabled": ["", "no", "999", "0", "infrastructure", "Disabled"],
            "wrong-interface": ["wlan1", "yes", "999", "0", "infrastructure", "Elsewhere"],
            "other-ap": ["", "yes", "999", "0", "ap", "Another AP"],
        }
        listing = "\n".join(f"{uuid}:802-11-wireless" for uuid in ["ap", *rows])
        with patch.object(backend, "run", return_value=listing), \
             patch.object(backend, "values", side_effect=lambda _, *args: rows[args[-1]]):
            self.assertEqual([p.uuid for p in backend.profiles()], ["recent", "high", "low"])

    def test_retry_does_not_postpone_an_armed_watchdog(self):
        backend = NetworkManager()
        with patch.object(backend, "run", return_value="waiting\n") as run:
            backend.arm_recovery()
        self.assertEqual(run.call_count, 1)

    def test_activation_requires_connected_state_and_matching_uuid(self):
        backend = NetworkManager()
        for status in (Status("other", 100), Status("client", 60)):
            with patch.object(backend, "run"), patch.object(backend, "status", return_value=status):
                self.assertFalse(backend.activate("client"))


if __name__ == "__main__":
    unittest.main()
