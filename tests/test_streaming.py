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
    def test_stream_upstream_failure_before_content_returns_502_json(self, _stream):
        # No content was produced yet, so the failure must be a normal JSON
        # error response -- not an empty 200 SSE stream that just stops.
        status, headers, body, raw = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash", "stream": True,
             "messages": [{"role": "user", "content": "hello"}]},
            headers=self.auth())
        self.assertEqual(status, 502)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(body["error"]["code"], "upstream_error")
        self.assertIn("upstream", body["error"]["message"])
        self.assertNotIn(b"data: ", raw)

    @mock.patch("gemini_web2api.server.generate_stream",
                side_effect=TimeoutError("timed out"))
    def test_stream_upstream_timeout_before_content_returns_504_json(self, _stream):
        status, _headers, body, _raw = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash", "stream": True,
             "messages": [{"role": "user", "content": "hello"}]},
            headers=self.auth())
        self.assertEqual(status, 504)
        self.assertEqual(body["error"]["code"], "upstream_timeout")

    def test_stream_failure_mid_stream_emits_error_event(self, *_):
        def flaky():
            yield "partial"
            raise RuntimeError("upstream dropped")

        with mock.patch("gemini_web2api.server.generate_stream", return_value=flaky()):
            status, headers, _body, raw = self.post_json(
                "/v1/chat/completions",
                {"model": "gemini-3.6-flash", "stream": True,
                 "messages": [{"role": "user", "content": "hello"}]},
                headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/event-stream")
        chunks = [json.loads(line) for line in _sse_data_lines(raw)]
        contents = [c["choices"][0]["delta"].get("content")
                    for c in chunks if "choices" in c]
        self.assertIn("partial", contents)
        # The last data event must be an error, with no finish_reason=stop
        # and no [DONE] sentinel pretending the stream completed.
        self.assertIn("error", chunks[-1])
        self.assertEqual(chunks[-1]["error"]["code"], "upstream_error")
        self.assertIn("upstream", chunks[-1]["error"]["message"])
        stops = [c for c in chunks if "choices" in c
                 and c["choices"][0].get("finish_reason") == "stop"]
        self.assertEqual(stops, [])
        self.assertNotIn("data: [DONE]", raw.decode())

    @mock.patch("gemini_web2api.server.generate_stream",
                side_effect=RuntimeError("boom"))
    def test_google_stream_upstream_failure_before_content_returns_502_json(self, _stream):
        status, headers, body, raw = self.post_json(
            "/v1beta/models/gemini-3.6-flash:streamGenerateContent",
            {"contents": [{"role": "user", "parts": [{"text": "Stream this"}]}]},
            headers=self.auth())
        self.assertEqual(status, 502)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(body["error"]["status"], "UNAVAILABLE")
        self.assertNotIn(b"data: ", raw)

    def test_google_stream_failure_mid_stream_emits_error_event(self, *_):
        def flaky():
            yield "part"
            raise RuntimeError("upstream dropped")

        with mock.patch("gemini_web2api.server.generate_stream", return_value=flaky()):
            status, _headers, _body, raw = self.post_json(
                "/v1beta/models/gemini-3.6-flash:streamGenerateContent",
                {"contents": [{"role": "user", "parts": [{"text": "Stream this"}]}]},
                headers=self.auth())
        self.assertEqual(status, 200)
        chunks = [json.loads(line) for line in _sse_data_lines(raw)]
        texts = [c["candidates"][0]["content"]["parts"][0]["text"]
                 for c in chunks if "candidates" in c and c["candidates"]
                 and "content" in c["candidates"][0]]
        self.assertEqual(texts, ["part"])
        self.assertIn("error", chunks[-1])
        self.assertEqual(chunks[-1]["error"]["status"], "UNAVAILABLE")
        self.assertFalse(any(c.get("candidates", [{}])[0].get("finishReason") == "STOP"
                             for c in chunks if c.get("candidates")))


if __name__ == "__main__":
    unittest.main()
