"""Streaming (SSE) for chat completions, Responses, and Google routes."""
import json
import unittest
from unittest import mock

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin


def _sse_data_lines(body_bytes):
    return [line[len("data: "):] for line in body_bytes.decode().splitlines()
            if line.startswith("data: {")]


class StreamingTests(GatewayHarnessMixin, unittest.TestCase):
    @mock.patch("gemini_web2api.server.generate_stream", return_value=iter(["hel", "lo"]))
    def test_chat_streaming_sse(self, _stream):
        status, headers, _body, raw = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash", "stream": True,
             "messages": [{"role": "user", "content": "hello"}]},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/event-stream")
        chunks = [json.loads(line) for line in _sse_data_lines(raw)]
        self.assertEqual(chunks[0]["choices"][0]["delta"], {"role": "assistant"})
        contents = [c["choices"][0]["delta"].get("content") for c in chunks[1:-1]]
        self.assertEqual(contents, ["hel", "lo"])
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")
        self.assertTrue(raw.decode().endswith("data: [DONE]\n\n"))

    @mock.patch("gemini_web2api.server.generate", return_value="buffered")
    def test_responses_streaming_events(self, _generate):
        status, headers, _body, raw = self.post_json(
            "/v1/responses",
            {"model": "gemini-3.6-flash", "input": "hello", "stream": True},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/event-stream")
        text = raw.decode()
        for event in ("response.created", "response.output_item.added",
                      "response.output_text.delta", "response.completed"):
            self.assertIn(f"event: {event}", text)
        self.assertIn('"delta": "buffered"', text)

    @mock.patch("gemini_web2api.server.generate_stream", return_value=iter(["streamed"]))
    def test_google_stream_generate_content_sse(self, _stream):
        status, headers, _body, raw = self.post_json(
            "/v1beta/models/gemini-3.6-flash:streamGenerateContent",
            {"contents": [{"role": "user", "parts": [{"text": "Stream this"}]}]},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/event-stream")
        chunks = [json.loads(line) for line in _sse_data_lines(raw)]
        texts = [c["candidates"][0]["content"]["parts"][0]["text"]
                 for c in chunks if "candidates" in c and c["candidates"]
                 and "content" in c["candidates"][0]]
        self.assertEqual(texts, ["streamed"])

    @mock.patch("gemini_web2api.server.generate_stream",
                side_effect=RuntimeError("boom"))
    def test_stream_upstream_failure_terminates_stream(self, _stream):
        # Headers already sent (200 SSE) -- stream must terminate cleanly
        # instead of hanging and must not fabricate content.
        status, _headers, _body, raw = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash", "stream": True,
             "messages": [{"role": "user", "content": "hello"}]},
            headers=self.auth())
        self.assertEqual(status, 200)
        self.assertNotIn(b"fabricated", raw)


if __name__ == "__main__":
    unittest.main()
