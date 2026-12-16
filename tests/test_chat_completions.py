"""POST /v1/chat/completions + /v1/responses + /v1beta generateContent."""
import json
import unittest
from unittest import mock

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin


class ChatCompletionTests(GatewayHarnessMixin, unittest.TestCase):
    def chat(self, payload):
        return self.post_json("/v1/chat/completions", payload, headers=self.auth())

    @mock.patch("gemini_web2api.server.generate", return_value="Hello back")
    def test_normal_completion(self, generate):
        status, _, body, _ = self.chat({
            "model": "gemini-3.5-flash",
            "messages": [{"role": "user", "content": "Hello"}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["object"], "chat.completion")
        self.assertEqual(body["choices"][0]["message"]["content"], "Hello back")
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertIn("usage", body)

    @mock.patch("gemini_web2api.server.generate", return_value="ok")
    def test_multi_turn_history_is_included_in_prompt(self, generate):
        status, _, _, _ = self.chat({
            "model": "gemini-3.6-flash",
            "messages": [
                {"role": "system", "content": "Be concise"},
                {"role": "user", "content": "My name is Ada"},
                {"role": "assistant", "content": "Nice to meet you"},
                {"role": "user", "content": "What is my name?"},
            ],
        })
        self.assertEqual(status, 200)
        prompt = generate.call_args.args[0]
        for fragment in ("Be concise", "My name is Ada", "Nice to meet you", "What is my name?"):
            self.assertIn(fragment, prompt)

    @mock.patch("gemini_web2api.server.generate", return_value="வணக்கம், சொல்லுங்கள்!")
    def test_tamil_unicode_round_trip(self, generate):
        status, _, body, _ = self.chat({
            "model": "gemini-3.6-flash",
            "messages": [{"role": "user", "content": "தமிழில் வணக்கம் சொல்லுங்கள்"}],
        })
        self.assertEqual(status, 200)
        content = body["choices"][0]["message"]["content"]
        self.assertIn("வணக்கம்", content)
        self.assertIn("தமிழில்", generate.call_args.args[0])

    @mock.patch("gemini_web2api.server.generate", return_value="def add(a, b):\n    return a + b")
    def test_coding_question(self, generate):
        status, _, body, _ = self.chat({
            "model": "gemini-3.5-flash-thinking",
            "messages": [{"role": "user",
                          "content": "Write a Python function add(a, b)"}],
        })
        self.assertEqual(status, 200)
        self.assertIn("def add", body["choices"][0]["message"]["content"])
        self.assertIn("add(a, b)", generate.call_args.args[0])

    @mock.patch("gemini_web2api.server.generate")
    def test_tool_calling_parsed_into_openai_shape(self, generate):
        generate.return_value = (
            "```tool_call\n"
            '{"name": "get_weather", "arguments": {"city": "Tokyo"}}\n'
            "```"
        )
        status, _, body, _ = self.chat({
            "model": "gemini-3.6-flash",
            "messages": [{"role": "user", "content": "Weather in Tokyo?"}],
            "tools": [{
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get weather",
                    "parameters": {"type": "object",
                                   "properties": {"city": {"type": "string"}},
                                   "required": ["city"]},
                },
            }],
        })
        self.assertEqual(status, 200)
        message = body["choices"][0]["message"]
        self.assertEqual(body["choices"][0]["finish_reason"], "tool_calls")
        self.assertEqual(len(message["tool_calls"]), 1)
        call = message["tool_calls"][0]
        self.assertEqual(call["function"]["name"], "get_weather")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"city": "Tokyo"})

    def test_invalid_json_rejected(self):
        status, _, _ = self.request(
            "POST", "/v1/chat/completions", headers=self.auth(),
            raw=b"{not json")
        self.assertEqual(status, 400)

    def test_non_object_json_rejected(self):
        status, _, _ = self.request(
            "POST", "/v1/chat/completions", headers=self.auth(),
            raw=b'["just", "a", "list"]')
        self.assertEqual(status, 400)

    def test_empty_messages_rejected(self):
        status, _, body, _ = self.chat({"model": "gemini-3.6-flash", "messages": []})
        self.assertEqual(status, 400)
        self.assertIn("empty", body["error"]["message"])

    @mock.patch("gemini_web2api.server.generate", side_effect=TimeoutError("timed out"))
    def test_upstream_timeout_is_504_not_fake_200(self, _generate):
        status, _, body, _ = self.chat({
            "model": "gemini-3.6-flash",
            "messages": [{"role": "user", "content": "hi"}],
        })
        self.assertEqual(status, 504)

    @mock.patch("gemini_web2api.server.generate",
                side_effect=RuntimeError("Gemini upstream rejected request: BardErrorInfo [123]"))
    def test_upstream_rejection_is_502(self, _generate):
        status, _, body, _ = self.chat({
            "model": "gemini-3.6-flash",
            "messages": [{"role": "user", "content": "hi"}],
        })
        self.assertEqual(status, 502)
        self.assertIn("upstream", body["error"]["message"])


class ResponsesApiTests(GatewayHarnessMixin, unittest.TestCase):
    @mock.patch("gemini_web2api.server.generate", return_value="response text")
    def test_responses_non_streaming(self, _generate):
        status, _, body, _ = self.post_json(
            "/v1/responses",
            {"model": "gemini-3.6-flash", "input": "hello"},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["object"], "response")
        self.assertEqual(body["status"], "completed")
        text = body["output"][0]["content"][0]["text"]
        self.assertEqual(text, "response text")


class GoogleApiTests(GatewayHarnessMixin, unittest.TestCase):
    @mock.patch("gemini_web2api.server.generate", return_value="google hello")
    def test_generate_content(self, _generate):
        status, _, body, _ = self.post_json(
            "/v1beta/models/gemini-3.6-flash:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
            headers=self.auth())
        self.assertEqual(status, 200)
        part = body["candidates"][0]["content"]["parts"][0]
        self.assertEqual(part["text"], "google hello")

    @mock.patch("gemini_web2api.server.generate", return_value="")
    def test_empty_upstream_response_is_502_not_fake_text(self, _generate):
        status, _, body, _ = self.post_json(
            "/v1beta/models/gemini-3.6-flash:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
            headers=self.auth())
        self.assertEqual(status, 502)
        self.assertEqual(body["error"]["status"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
