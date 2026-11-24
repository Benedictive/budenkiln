import os
from pathlib import Path
import unittest
import zipfile


@unittest.skipUnless(os.environ.get("BUDENKILN_WHEEL"), "Set BUDENKILN_WHEEL to check a built artifact")
class WheelArtifactTests(unittest.TestCase):
    def setUp(self):
        self.wheel = zipfile.ZipFile(Path(os.environ["BUDENKILN_WHEEL"]))
        self.addCleanup(self.wheel.close)

    def test_retired_modules_cannot_leak_from_an_old_build_cache(self):
        names = self.wheel.namelist()
        self.assertFalse(any(name.startswith("kiln/") for name in names))
        for old in ("hardware_controller.py", "hardware_interface.py", "mock_hardware_interface.py",
                    "budenkiln_cli.py", "budenkiln/models.py", "budenkiln/views.py", "budenkiln/rpc.py"):
            self.assertNotIn(old, names)

    def test_moved_runtime_and_offline_assets_are_in_the_wheel(self):
        for name in ("budenkiln/config/settings/production.py", "budenkiln/controller/service.py",
                     "budenkiln/controller/loop.py", "budenkiln/controller/rpc_server.py",
                     "budenkiln/ipc.py", "budenkiln/hardware/raspberry_pi.py",
                     "budenkiln/web/migrations/0001_initial.py",
                     "budenkiln/web/templates/budenkiln/index.html",
                     "budenkiln/web/static/budenkiln/chart.min.js"):
            self.assertIn(name, self.wheel.namelist())
