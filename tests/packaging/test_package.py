from importlib import resources

from django.apps import apps
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase


class PackageLayoutTests(SimpleTestCase):
    def test_django_label_and_existing_tables_are_preserved(self):
        config = apps.get_app_config("budenkiln")
        self.assertEqual(config.name, "budenkiln.web")
        self.assertEqual(config.get_model("TemperatureCurve")._meta.db_table, "budenkiln_temperaturecurve")
        self.assertEqual(config.get_model("TemperaturePoint")._meta.db_table, "budenkiln_temperaturepoint")

    def test_old_migrations_are_discovered_under_the_original_label(self):
        loader = MigrationLoader(None)
        self.assertIn(("budenkiln", "0001_initial"), loader.disk_migrations)
        self.assertEqual(loader.graph.leaf_nodes("budenkiln"), [("budenkiln", "0002_alter_temperaturecurve_name")])

    def test_templates_and_offline_javascript_are_packaged(self):
        package = resources.files("budenkiln.web")
        for name in ("templates/budenkiln/index.html", "static/budenkiln/app.js", "static/budenkiln/chart.min.js"):
            self.assertTrue(package.joinpath(name).is_file(), name)
