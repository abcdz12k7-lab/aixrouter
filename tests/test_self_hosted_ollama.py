"""Regression tests for independent self-hosted Ollama & role-alias routing."""
import json
import unittest

import httpx

from gemini_web2api.config import CONFIG
from gemini_web2api.providers import ProviderRegistry, reset_registry
from gemini_web2api.providers.openai_compat import OpenAICompatibleProvider

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin


class SelfHostedOllamaTests(GatewayHarnessMixin, unittest.TestCase):
    def test_authenticated_remote_ollama_sends_bearer_and_num_ctx(self):
        captured = {}

        def handler(request):
            captured["auth"] = request.headers.get("authorization")
            captured["url"] = str(request.url)
            if request.url.path.endswith("/api/ps"):
                return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:7b"}]})
            if request.url.path.endswith("/api/generate"):
                return httpx.Response(200, json={"done": True})
            captured["body"] = json.loads(request.content.decode())
            return httpx.Response(200, json={"choices": [{"message": {"content": "AIX_SELF_HOSTED_OK"}}]})

        saved = dict(CONFIG)
        try:
            CONFIG["ollama_num_ctx"] = 32768
            provider = OpenAICompatibleProvider(
                name="ollama",
                base_url="https://ollama.internal.example",
                api_key="ollama-secret-token",
                configured_models=["qwen2.5-coder:7b"],
                transport=httpx.MockTransport(handler),
            )
            out = provider.generate("qwen2.5-coder:7b", "hi")
            self.assertEqual(out, "AIX_SELF_HOSTED_OK")
            self.assertEqual(captured["auth"], "Bearer ollama-secret-token")
            self.assertEqual(captured["body"]["options"]["num_ctx"], 32768)
            self.assertEqual(provider.ollama_ps(), [{"name": "qwen2.5-coder:7b"}])
            self.assertTrue(provider.ollama_manage_model("qwen2.5-coder:7b", keep_alive=0))
        finally:
            CONFIG.clear()
            CONFIG.update(saved)

    def test_role_aliases_select_installed_self_hosted_models_without_external_keys(self):
        ollama = OpenAICompatibleProvider(
            name="ollama",
            base_url="http://localhost:11434",
            configured_models=["qwen2.5:3b", "qwen2.5-coder:7b", "deepseek-r1:7b"],
        )
        reg = ProviderRegistry(
            providers=[ollama],
            priority=["ollama"],
        )
        self.assertEqual(reg.resolve("aix-agent").routes[0].model, "qwen2.5-coder:7b")
        self.assertEqual(reg.resolve("aix-code").routes[0].model, "qwen2.5-coder:7b")
        self.assertEqual(reg.resolve("aix-fast").routes[0].model, "qwen2.5:3b")
        self.assertEqual(reg.resolve("aix-reasoning").routes[0].model, "deepseek-r1:7b")
        self.assertEqual(reg.resolve("aix-auto").routes[0].provider_name, "ollama")


if __name__ == "__main__":
    unittest.main()
