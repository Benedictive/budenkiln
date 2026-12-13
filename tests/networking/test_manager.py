"""Policy and failure tests; no network access or root privileges required."""

from pathlib import Path
from tempfile import TemporaryDirectory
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
        self.current = Status("--", 30)
        return False


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.backend = Backend(self.clock)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runtime = Path(directory.name)
        self.policy = NetworkPolicy(self.backend, self.runtime, self.clock)

    def tick_at(self, second):
        self.clock.now = second
        self.policy.tick()

    def test_boot_starts_hotspot_before_trying_visible_saved_network(self):
        self.backend.current = Status("--", 30)
        self.tick_at(0)
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertEqual(self.backend.calls, [("arm",), ("activate", "ap"), ("disarm",)])
        # Fake hotspot activation finishes at t=20, so the first scan is at t=50.
        self.tick_at(49)
        self.assertNotIn(("scan", CLIENT.ssid), self.backend.calls)
        self.tick_at(50)
        self.assertEqual(self.backend.current.uuid, "client")

    def test_boot_waits_for_hotspot_and_starts_idle_timer_when_ready(self):
        self.backend.current = Status("ap", 70)  # IP configuration in progress.
        self.tick_at(0)
        self.tick_at(5)
        self.assertFalse((self.runtime / "hotspot-started").exists())
        self.assertEqual(self.backend.calls, [])

        self.backend.current = Status("ap", 100)
        self.tick_at(10)
        self.assertTrue((self.runtime / "hotspot-started").exists())
        self.tick_at(39)
        self.assertEqual(self.backend.calls, [])
        self.tick_at(40)
        self.assertEqual(self.backend.current.uuid, "client")

    def test_boot_retries_stalled_hotspot_after_grace_period(self):
        self.backend.current = Status("ap", 70)
        self.tick_at(0)
        self.backend.current = Status("ap", 80)
        self.tick_at(14)
        self.assertEqual(self.backend.calls, [])
        self.tick_at(15)
        self.assertEqual(self.backend.calls, [("arm",), ("activate", "ap"), ("disarm",)])
        # The retry completes at t=35, which starts a fresh idle window.
        self.tick_at(64)
        self.assertNotIn(("scan", CLIENT.ssid), self.backend.calls)
        self.tick_at(65)
        self.assertEqual(self.backend.current.uuid, "client")

    def test_boot_retries_failed_hotspot_without_waiting_for_grace_period(self):
        self.backend.current = Status("ap", 70)
        self.tick_at(0)
        self.backend.current = Status("ap", 120)
        self.tick_at(5)
        self.assertEqual(self.backend.current, Status("ap", 100))
        self.assertIn(("activate", "ap"), self.backend.calls)

    def test_hotspot_starting_while_watchdog_arms_is_left_to_finish(self):
        self.backend.current = Status("--", 30)
        original = self.backend.arm_recovery

        def arm_and_start():
            original()
            self.backend.current = Status("ap", 70)

        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_start):
            self.tick_at(0)
        self.assertEqual(self.backend.calls, [("arm",), ("disarm",)])
        self.assertFalse((self.runtime / "hotspot-started").exists())

    def test_first_start_uses_hotspot_even_if_networkmanager_already_joined(self):
        self.backend.current = Status("client", 100)
        self.tick_at(0)
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertNotIn(("scan", CLIENT.ssid), self.backend.calls)

    def test_service_restart_preserves_maintenance_connection(self):
        self.tick_at(0)
        self.tick_at(30)
        self.assertEqual(self.backend.current.uuid, "client")
        self.backend.calls.clear()
        restarted = NetworkPolicy(self.backend, self.runtime, self.clock)
        restarted.tick()
        self.assertEqual(self.backend.calls, [])

    def test_hotspot_scans_after_full_idle_interval(self):
        self.backend.clients = True
        self.tick_at(0)
        self.tick_at(60)
        self.backend.clients = False
        self.tick_at(65)
        self.tick_at(94)
        self.assertEqual(self.backend.calls, [])
        self.tick_at(95)
        self.assertEqual(self.backend.current.uuid, "client")

    def test_client_arriving_during_scan_prevents_switch(self):
        self.backend.join_during_scan = True
        self.tick_at(0)
        self.tick_at(30)
        self.assertNotIn(("activate", "client"), self.backend.calls)
        self.assertFalse(self.backend.armed)
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_station_inspection_failure_does_not_drop_hotspot(self):
        with patch.object(self.backend, "has_clients", side_effect=NetworkError("iw failed")):
            with self.assertRaises(NetworkError):
                self.tick_at(0)
        self.assertEqual(self.backend.calls, [])

    def test_client_arriving_while_watchdog_arms_prevents_switch(self):
        original = self.backend.arm_recovery

        def arm_and_join():
            original()
            self.backend.clients = True

        self.tick_at(0)
        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_join):
            self.tick_at(30)
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertNotIn(("activate", "client"), self.backend.calls)
        self.assertFalse(self.backend.armed)

    def test_failed_watchdog_setup_prevents_activation(self):
        self.tick_at(0)
        with patch.object(self.backend, "arm_recovery", side_effect=NetworkError("timer failed")):
            with self.assertRaises(NetworkError):
                self.tick_at(30)
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_inspection_failure_after_arming_does_not_leave_stray_watchdog(self):
        self.tick_at(0)
        with patch.object(self.backend, "has_clients", side_effect=[
                False, False, NetworkError("station inspection failed")]):
            with self.assertRaises(NetworkError):
                self.tick_at(30)
        self.assertFalse(self.backend.armed)
        self.assertFalse(any(c[0] == "activate" for c in self.backend.calls))

    def test_idle_hotspot_scans_every_30_seconds_without_dropping_ap(self):
        self.backend.visible.clear()
        for second in (0, 29, 30, 59, 60):
            self.tick_at(second)
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)] * 2)

    def test_failed_scan_keeps_three_minute_backoff_even_if_clients_visit(self):
        self.backend.scan_error = True
        self.tick_at(0)
        self.tick_at(30)
        self.backend.clients = True
        self.tick_at(40)
        self.backend.clients = False
        self.tick_at(45)
        self.tick_at(209)
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)])
        self.tick_at(210)
        self.assertEqual(self.backend.calls, [("scan", CLIENT.ssid)] * 2)

    def test_failed_scan_does_not_switch_to_an_earlier_scan_result(self):
        self.backend.saved.append(OTHER)
        self.tick_at(0)
        with patch.object(self.backend, "scan", side_effect=[True, NetworkError("busy")]):
            self.tick_at(30)
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_failed_client_activation_restores_hotspot(self):
        self.backend.successful = {"ap"}
        self.tick_at(0)
        self.tick_at(30)
        self.assertEqual(self.backend.current.uuid, "ap")
        self.assertFalse(self.backend.armed)
        self.assertIn(("activate", "ap"), self.backend.calls)
        self.backend.calls.clear()
        self.tick_at(75)
        self.assertEqual(self.backend.calls, [])

    def test_failed_activation_with_hotspot_still_up_does_not_restart_it(self):
        self.tick_at(0)
        with patch.object(self.backend, "activate", return_value=False) as activate:
            self.tick_at(30)
        activate.assert_called_once_with("client", timeout=20)
        self.assertFalse(self.backend.armed)

    def test_failed_hotspot_recovery_leaves_watchdog_armed(self):
        self.backend.successful.clear()
        self.tick_at(0)
        with self.assertRaises(NetworkError):
            self.tick_at(30)
        self.assertTrue(self.backend.armed)
        self.assertNotIn(("disarm",), self.backend.calls)

    def test_connection_attempts_are_bounded(self):
        self.backend.saved = [Profile(str(n), CLIENT.ssid, 0, 0) for n in range(8)]
        self.backend.successful = {"ap"}
        self.tick_at(0)
        self.tick_at(30)
        self.assertEqual([c for c in self.backend.calls if c[0] == "activate"], [
            ("activate", "0"), ("activate", "1"), ("activate", "2"), ("activate", "ap")])

    def test_stalled_networkmanager_reconnect_falls_back(self):
        self.tick_at(0)
        self.backend.current = Status("client", 60)
        self.tick_at(5)
        self.tick_at(34)
        self.assertEqual(self.backend.calls, [])
        self.tick_at(35)
        self.assertEqual(self.backend.current.uuid, "ap")

    def test_reconnect_finishing_while_watchdog_arms_keeps_client_link(self):
        self.tick_at(0)
        self.backend.current = Status("--", 30)
        original = self.backend.arm_recovery

        def arm_and_connect():
            original()
            self.backend.current = Status("client", 100)

        with patch.object(self.backend, "arm_recovery", side_effect=arm_and_connect):
            self.tick_at(5)
        self.assertEqual(self.backend.current.uuid, "client")
        self.assertFalse(self.backend.armed)
        self.assertNotIn(("activate", "ap"), self.backend.calls)

    def test_override_keeps_hotspot_without_scanning(self):
        self.tick_at(0)
        self.backend.current = Status("client", 100)
        override = self.runtime / "force-hotspot"
        override.touch()
        self.tick_at(5)
        self.assertEqual(self.backend.current.uuid, "ap")
        self.backend.calls.clear()
        self.tick_at(60)
        override.unlink()
        self.tick_at(65)
        self.tick_at(94)
        self.assertEqual(self.backend.calls, [])
        self.tick_at(95)
        self.assertEqual(self.backend.current.uuid, "client")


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
