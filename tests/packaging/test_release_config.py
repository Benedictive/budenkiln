from pathlib import Path
import tempfile
import unittest

from scripts.release_config import CONFIG_FILES, SETTINGS_MODULE, capture, migrate_settings, restore


class ReleaseConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.env = self.root / "etc/budenkiln/web.env"
        self.env.parent.mkdir(parents=True)

    def test_migration_preserves_secret_custom_hosts_and_database(self):
        other = "BUDENKILN_SECRET_KEY=test-secret\nBUDENKILN_ALLOWED_HOSTS=custom.local\nBUDENKILN_DATABASE=/custom/data.sqlite3\n"
        self.env.write_text("DJANGO_SETTINGS_MODULE='kiln.production'\n" + other)
        self.env.chmod(0o640)
        migrate_settings(self.env)
        self.assertEqual(self.env.read_text(), f"DJANGO_SETTINGS_MODULE={SETTINGS_MODULE}\n" + other)
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o640)
        migrate_settings(self.env)
        self.assertEqual(self.env.read_text(), f"DJANGO_SETTINGS_MODULE={SETTINGS_MODULE}\n" + other)

    def test_custom_settings_are_not_overwritten(self):
        original = "DJANGO_SETTINGS_MODULE=site_custom.settings\n"
        self.env.write_text(original)
        with self.assertRaises(ValueError):
            migrate_settings(self.env)
        self.assertEqual(self.env.read_text(), original)

    def test_missing_setting_is_added_without_changing_existing_values(self):
        self.env.write_text("BUDENKILN_SECRET_KEY=test-secret")
        migrate_settings(self.env)
        self.assertEqual(self.env.read_text(), "BUDENKILN_SECRET_KEY=test-secret\n"
                         f"DJANGO_SETTINGS_MODULE={SETTINGS_MODULE}\n")

    def test_snapshot_restores_previous_files_and_removes_new_configuration(self):
        original = "DJANGO_SETTINGS_MODULE=kiln.production\n"
        self.env.write_text(original)
        self.env.chmod(0o640)
        snapshot = self.root / "backup"
        capture(snapshot, self.root)
        migrate_settings(self.env)
        new = self.root / "etc/systemd/system/budenkiln-web.service"
        new.parent.mkdir(parents=True)
        new.write_text("new unit")
        restore(snapshot, self.root)
        self.assertEqual(self.env.read_text(), original)
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o640)
        self.assertFalse(new.exists())
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o700)

    def test_snapshot_preserves_configuration_symlinks(self):
        target = self.root / "etc/budenkiln/nginx.conf"
        target.symlink_to("nginx-original.conf")
        snapshot = self.root / "backup"
        capture(snapshot, self.root)
        target.unlink()
        target.write_text("replacement")
        restore(snapshot, self.root)
        self.assertTrue(target.is_symlink())
        self.assertEqual(str(target.readlink()), "nginx-original.conf")

    def test_rejects_unexpected_restore_paths_before_changing_files(self):
        self.env.write_text("original")
        snapshot = self.root / "backup"
        capture(snapshot, self.root)
        (snapshot / "manifest.json").write_text('{"../../unexpected":{"kind":"absent"}}')
        with self.assertRaises(ValueError):
            restore(snapshot, self.root)
        self.assertEqual(self.env.read_text(), "original")
