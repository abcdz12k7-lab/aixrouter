"""GET /, /health, /ready -- public, lightweight, no upstream call."""
import unittest
from unittest import mock

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin


class HealthTests(GatewayHarnessMixin, unittest.TestCase):
    def test_root_returns_service_info_without_auth(self):
        status, _, body = self.get_json("/")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "Aix Gemini Gateway")
        self.assertEqual(body["status"], "running")
        self.assertIn("version", body)

    @mock.patch("gemini_web2api.server.generate")
    def test_health_is_public_and_does_not_call_upstream(self, generate):
        status, _, body = self.get_json("/health")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "healthy"})
        generate.assert_not_called()

    def test_ready_is_public(self):
        status, _, body = self.get_json("/ready")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ready")
        self.assertIn("checks", body)
        # No configuration secrets in readiness output.
        self.assertNotIn("api_keys", str(body))

    def test_unknown_path_is_404(self):
        status, _, body = self.get_json("/no-such-route")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
