"""Gateway API-key authentication on every /v1* route."""
import unittest
from unittest import mock

from gemini_web2api.config import CONFIG

try:
    from tests._gateway_harness import TEST_KEY, SECOND_KEY, GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import TEST_KEY, SECOND_KEY, GatewayHarnessMixin


class AuthenticationTests(GatewayHarnessMixin, unittest.TestCase):
    gateway_keys = [TEST_KEY, SECOND_KEY]

    def test_missing_key_rejected_on_models(self):
        status, _, body = self.get_json("/v1/models")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["type"], "authentication_error")

    def test_invalid_key_rejected_on_models(self):
        status, _, _ = self.get_json("/v1/models", headers=self.auth("sk-aix-wrong"))
        self.assertEqual(status, 401)

    def test_valid_bearer_key_accepted(self):
        status, _, body = self.get_json("/v1/models", headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["object"], "list")

    def test_second_rotated_key_accepted(self):
        status, _, _ = self.get_json("/v1/models", headers=self.auth(SECOND_KEY))
        self.assertEqual(status, 200)

    def test_x_api_key_header_accepted(self):
        status, _, _ = self.get_json("/v1/models", headers={"x-api-key": TEST_KEY})
        self.assertEqual(status, 200)

    def test_missing_key_rejected_on_chat(self):
        status, _, body, _ = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash",
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 401)
        self.assertIn("error", body)

    def test_missing_key_rejected_on_google_routes(self):
        status, _, body = self.get_json("/v1beta/models")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["status"], "UNAUTHENTICATED")
        status, _, _, _ = self.post_json(
            "/v1beta/models/gemini-3.6-flash:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]})
        self.assertEqual(status, 401)

    def test_google_query_key_accepted(self):
        status, _, body = self.get_json(f"/v1beta/models?key={TEST_KEY}")
        self.assertEqual(status, 200)
        self.assertIn("models", body)

    def test_invalid_key_rejected_on_responses(self):
        status, _, _, _ = self.post_json(
            "/v1/responses", {"model": "gemini-3.6-flash", "input": "hi"},
            headers=self.auth("nope"))
        self.assertEqual(status, 401)

    def test_auth_disabled_only_when_explicitly_configured(self):
        saved = dict(CONFIG)
        try:
            CONFIG["require_api_key"] = False
            CONFIG["api_keys"] = []
            status, _, _ = self.get_json("/v1/models")
            self.assertEqual(status, 200)
        finally:
            CONFIG.clear()
            CONFIG.update(saved)


if __name__ == "__main__":
    unittest.main()
