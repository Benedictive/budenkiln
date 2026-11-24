from unittest.mock import patch

from django.test import TestCase

from budenkiln.web.models import TemperatureCurve, TemperaturePoint
from budenkiln.ipc import ControllerUnavailable


class WebCompatibilityTests(TestCase):
    def setUp(self):
        self.curve = TemperatureCurve.objects.create(name="Test curve")

    def test_page_includes_saved_curve_and_local_assets(self):
        response = self.client.get("/budenkiln/")
        self.assertEqual(list(response.context["existing_curves"]), [self.curve])
        self.assertContains(response, "/static/budenkiln/app.js")

    def test_curve_creation_and_duplicate_validation(self):
        response = self.client.post("/budenkiln/api/curve", {"name": "New curve"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.client.post("/budenkiln/api/curve", {"name": "New curve"}).status_code, 400)

    @patch("budenkiln.web.views.controller_rpc")
    def test_curve_submission_preserves_rpc_payload(self, rpc):
        response = self.client.post("/budenkiln/api/curve/Test%20curve/point",
                                    [{"time": 0, "temperature": 100},
                                     {"time": 60, "temperature": 200}],
                                    content_type="application/json")
        self.assertEqual(response.status_code, 201)
        rpc.assert_called_once_with("set_curve", {0: 100, 60: 200})

    @patch("budenkiln.web.views.controller_rpc")
    def test_invalid_points_do_not_erase_saved_curve(self, rpc):
        TemperaturePoint.objects.create(curve=self.curve, time=0, temperature=100)
        response = self.client.post("/budenkiln/api/curve/Test%20curve/point",
                                    [{"time": -1, "temperature": 100}],
                                    content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.curve.temperaturepoint_set.count(), 1)
        rpc.assert_not_called()

    @patch("budenkiln.web.views.controller_rpc", return_value={"1": 10.0})
    def test_history(self, rpc):
        response = self.client.get("/budenkiln/api/history")
        self.assertEqual(response.json(), {"1": 10.0})

    @patch("budenkiln.web.views.controller_rpc")
    def test_shutdown(self, rpc):
        self.assertEqual(self.client.post("/budenkiln/api/shutdown").status_code, 200)
        rpc.assert_called_once_with("shutdown_kiln", None)

    @patch("budenkiln.web.views.controller_rpc", side_effect=ControllerUnavailable("offline"))
    def test_controller_failure_is_503_without_retry(self, rpc):
        response = self.client.post("/budenkiln/api/shutdown")
        self.assertEqual(response.status_code, 503)
        rpc.assert_called_once()

    @patch("budenkiln.web.views.controller_rpc", side_effect=ControllerUnavailable("offline"))
    def test_web_liveness_is_independent_of_controller(self, rpc):
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        rpc.assert_not_called()
        self.assertEqual(self.client.get("/health/ready").status_code, 503)
