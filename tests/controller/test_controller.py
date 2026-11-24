import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from budenkiln.ipc import ControllerUnavailable, controller_rpc


class ControllerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="budenkiln-test-")
        self.env = dict(os.environ, BUDENKILN_HARDWARE="mock",
                        BUDENKILN_CONTROLLER_LOCK=self.directory.name + "/lock",
                        BUDENKILN_RPC_ENDPOINT="ipc://" + self.directory.name + "/rpc",
                        BUDENKILN_RPC_TIMEOUT_MS="200")
        self.log = tempfile.TemporaryFile()
        self.process = subprocess.Popen([sys.executable, "-m", "budenkiln.controller.service"],
                                        env=self.env, stdout=self.log, stderr=self.log)
        self.environ = patch.dict(os.environ, self.env)
        self.environ.start()
        for _ in range(30):
            try:
                if controller_rpc("status", None)["controller"]:
                    break
            except ControllerUnavailable:
                time.sleep(0.05)
        else:
            self.log.seek(0)
            self.fail(self.log.read().decode())

    def tearDown(self):
        self.environ.stop()
        if self.process.poll() is None:
            self.process.terminate()
        self.process.wait(timeout=5)
        self.log.close()
        self.directory.cleanup()

    def test_concurrent_requests_and_curve_key_normalization(self):
        self.assertTrue(controller_rpc("set_curve", {0: 100, 60: 200}))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: controller_rpc("status", None), range(12)))
        self.assertTrue(all(item["hardware"] == "mock" for item in results))

    def test_invalid_commands_do_not_kill_controller(self):
        for method, payload in [("signal_handler", None), ("set_curve", {0: 100}),
                                ("set_curve", {0: "invalid", 60: 100})]:
            with self.assertRaises(ControllerUnavailable):
                controller_rpc(method, payload)
        self.assertTrue(controller_rpc("status", None)["controller"])

    def test_second_controller_cannot_acquire_lock(self):
        second = subprocess.run([sys.executable, "-m", "budenkiln.controller.service"], env=self.env,
                                capture_output=True, timeout=3)
        self.assertNotEqual(second.returncode, 0)
        self.assertTrue(controller_rpc("status", None)["controller"])

    def test_clean_shutdown_and_bounded_unavailability(self):
        controller_rpc("shutdown_kiln", None)
        self.assertEqual(self.process.wait(timeout=5), 0)
        started = time.monotonic()
        with self.assertRaises(ControllerUnavailable):
            controller_rpc("status", None)
        self.assertLess(time.monotonic() - started, 1)

    def test_control_thread_failure_exits_process(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        source = '''from budenkiln.controller import service as h
from budenkiln.hardware.mock import MockInterface
def fail(self): raise ValueError("Injected sensor failure")
MockInterface.get_temperature=fail
service=h.KilnService()
service._controller._loop_duration_s=0.01
service.set_curve({0:100, 60:200})
service.start()
'''
        failed = subprocess.run([sys.executable, "-c", source], env=self.env,
                                capture_output=True, timeout=5)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"Controller or RPC thread exited", failed.stderr)
