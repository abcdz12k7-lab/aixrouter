"""Regression tests for audit fixes: 405s, X-Request-Id, 422 validation, SSRF, sorry-redirect, options."""
import json
import unittest
from unittest import mock

import httpx

from gemini_web2api import gemini as gemini_mod
from gemini_web2api import multimodal as mm
from gemini_web2api.providers.gemini_api import GeminiApiProvider
from gemini_web2api.providers.openai_compat import OpenAICompatibleProvider
from gemini_web2api.providers.web import GeminiWebProvider

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin


class AuditHttpFixesTests(GatewayHarnessMixin, unittest.TestCase):
    def test_405_on_unsupported_method_and_wrong_method_for_known_routes(self):
        # GET on POST-only route -> 405 with Allow: POST, OPTIONS
        status, headers, body = self.get_json("/v1/chat/completions", headers=self.auth())
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["code"], "method_not_allowed")
        self.assertIn("param", body["error"])
        self.assertIn("POST", headers.get("Allow", ""))

        # POST on GET-only route -> 405 with Allow: GET, HEAD, OPTIONS
        status, headers, body, _ = self.post_json("/health", {})
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["code"], "method_not_allowed")
        self.assertIn("GET", headers.get("Allow", ""))

        # PUT on /v1/models -> 405 JSON
        status, _, body = self.request("PUT", "/v1/models", body={}, headers=self.auth())
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body)["error"]["code"], "method_not_allowed")

    def test_x_request_id_generated_and_propagated(self):
        status, headers, _ = self.get_json("/health")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("X-Request-Id", "").startswith("req_"))

        status, headers, _ = self.get_json(
            "/health", headers={"X-Request-Id": "client-trace-123"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Request-Id"), "client-trace-123")

    def test_422_validation_errors_with_param(self):
        for payload, expected_param in [
            ({"model": "gemini-3.6-flash", "messages": ["not-a-dict"]}, "messages"),
            ({"model": "gemini-3.6-flash", "messages": [{"role": "user", "content": "hi"}], "temperature": 9.9}, "temperature"),
            ({"model": "gemini-3.6-flash", "messages": [{"role": "user", "content": "hi"}], "max_tokens": -5}, "max_tokens"),
            ({"model": "gemini-3.6-flash", "messages": [{"role": "user", "content": "hi"}], "response_format": {"type": "xml"}}, "response_format"),
        ]:
            status, _, body, _ = self.post_json("/v1/chat/completions", payload, headers=self.auth())
            self.assertEqual(status, 422)
            self.assertEqual(body["error"]["param"], expected_param)

    @mock.patch("gemini_web2api.server.generate", return_value='{"ok": true}STOP_HEREignored')
    def test_web_provider_honors_stop_and_response_format(self, mock_gen):
        status, _, body, _ = self.post_json(
            "/v1/chat/completions",
            {
                "model": "gemini-3.6-flash",
                "messages": [{"role": "user", "content": "Return ok"}],
                "stop": ["STOP_HERE"],
                "response_format": {"type": "json_object"},
            },
            headers=self.auth(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"], '{"ok": true}')
        sent_prompt = mock_gen.call_args.args[0]
        self.assertIn("Reply with valid JSON only", sent_prompt)


class ProviderOptionsAndSsrfTests(unittest.TestCase):
    def test_gemini_api_forwards_generation_config(self):
        captured = {}

        def handler(request):
            captured["json"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]},
            )

        provider = GeminiApiProvider(
            api_key="test-key",
            configured_models=["gemini-2.5-flash"],
            transport=httpx.MockTransport(handler),
        )
        out = provider.generate(
            "gemini-2.5-flash",
            "hi",
            options={
                "temperature": 0.2,
                "max_tokens": 128,
                "stop": ["END"],
                "response_format": {"type": "json_object"},
            },
        )
        self.assertEqual(out, "{}")
        cfg = captured["json"]["generationConfig"]
        self.assertEqual(cfg["temperature"], 0.2)
        self.assertEqual(cfg["maxOutputTokens"], 128)
        self.assertEqual(cfg["stopSequences"], ["END"])
        self.assertEqual(cfg["responseMimeType"], "application/json")

    def test_openai_compat_forwards_options(self):
        captured = {}

        def handler(request):
            captured["json"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}]},
            )

        provider = OpenAICompatibleProvider(
            base_url="https://api.example.com/v1",
            api_key="test-key",
            configured_models=["gpt-test"],
            transport=httpx.MockTransport(handler),
        )
        out = provider.generate(
            "gpt-test",
            "hi",
            options={"temperature": 0.5, "max_tokens": 64, "stop": ["!"]},
        )
        self.assertEqual(out, "ok")
        self.assertEqual(captured["json"]["temperature"], 0.5)
        self.assertEqual(captured["json"]["max_tokens"], 64)
        self.assertEqual(captured["json"]["stop"], ["!"])

    def test_ssrf_blocks_private_loopback_and_metadata_urls(self):
        for bad_url in [
            "http://127.0.0.1:8080/secret",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal.png",
            "http://[::1]/secret",
            "file:///etc/passwd",
        ]:
            self.assertFalse(mm.is_safe_public_url(bad_url), bad_url)
            self.assertEqual(mm.fetch_image_bytes(bad_url), b"")

    def test_sorry_redirect_raises_non_retryable_challenge(self):
        transport = httpx.MockTransport(
            lambda req: httpx.Response(
                302,
                headers={"location": "https://www.google.com/sorry/index?continue=x"},
            )
        )
        client = httpx.Client(transport=transport, follow_redirects=False)
        with mock.patch.object(gemini_mod, "_get_httpx_client", return_value=client):
            with self.assertRaises(gemini_mod.UpstreamChallengeError) as ctx:
                list(gemini_mod.generate_stream("hello", 1, 4))
            self.assertEqual(ctx.exception.status, 503)
            self.assertFalse(ctx.exception.retryable)


if __name__ == "__main__":
    unittest.main()
