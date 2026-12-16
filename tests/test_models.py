"""Model listing + model validation against the real upstream registry."""
import unittest
from unittest import mock

from gemini_web2api.models import MODELS, resolve_model

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin

EXPECTED_MODELS = {
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-thinking",
    "gemini-3.5-flash-thinking-lite",
    "gemini-3.1-pro",
    "gemini-3.1-pro-enhanced",
    "gemini-auto",
    "gemini-flash-lite",
}


class ModelRegistryTests(unittest.TestCase):
    def test_registry_matches_verified_upstream_list(self):
        self.assertEqual(set(MODELS), EXPECTED_MODELS)

    def test_alias_is_marked_not_hidden(self):
        self.assertEqual(MODELS["gemini-3.5-flash"].get("alias_of"), "gemini-3.6-flash")

    def test_pro_models_marked_as_requiring_cookie(self):
        self.assertTrue(MODELS["gemini-3.1-pro"].get("requires_cookie"))
        self.assertTrue(MODELS["gemini-3.1-pro-enhanced"].get("requires_cookie"))

    def test_thinking_suffixes_resolve(self):
        for level in (0, 2, 4):
            name, _mode, think, err, _extra = resolve_model(
                f"gemini-3.5-flash-thinking@think={level}")
            self.assertIsNone(err)
            self.assertEqual(name, "gemini-3.5-flash-thinking")
            self.assertEqual(think, level)

    def test_invalid_thinking_levels_rejected(self):
        for bad in ("gemini-3.5-flash-thinking@think=9",
                    "gemini-3.5-flash-thinking@think=x"):
            _n, _m, _t, err, _e = resolve_model(bad)
            self.assertIsNotNone(err)

    def test_unknown_model_rejected_not_aliased_to_flash(self):
        name, mode, think, err, extra = resolve_model("gemini-does-not-exist")
        self.assertIsNone(name)
        self.assertTrue(err.startswith("Unknown model"))


class ModelEndpointTests(GatewayHarnessMixin, unittest.TestCase):
    def test_v1_models_openai_format(self):
        status, _, body = self.get_json("/v1/models", headers=self.auth())
        self.assertEqual(status, 200)
        ids = {item["id"] for item in body["data"]}
        self.assertEqual(ids, EXPECTED_MODELS)
        for item in body["data"]:
            self.assertEqual(item["object"], "model")

    def test_v1beta_models_google_format(self):
        status, _, body = self.get_json("/v1beta/models", headers=self.auth())
        self.assertEqual(status, 200)
        names = {item["name"] for item in body["models"]}
        self.assertIn("models/gemini-3.5-flash-thinking", names)

    @mock.patch("gemini_web2api.server.generate")
    def test_unknown_model_chat_returns_404(self, generate):
        status, _, body, _ = self.post_json(
            "/v1/chat/completions",
            {"model": "gpt-999-ultra",
             "messages": [{"role": "user", "content": "hi"}]},
            headers=self.auth())
        self.assertEqual(status, 404)
        self.assertIn("Unknown model", body["error"]["message"])
        generate.assert_not_called()

    @mock.patch("gemini_web2api.server.generate", return_value="ok")
    def test_thinking_suffix_model_accepted(self, generate):
        status, _, body, _ = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.5-flash-thinking@think=2",
             "messages": [{"role": "user", "content": "hi"}]},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(generate.call_args.args[2], 2)  # think_mode


if __name__ == "__main__":
    unittest.main()
