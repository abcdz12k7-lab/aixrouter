"""Provider protocol, retry, discovery, routing and fallback tests.

All HTTP calls use ``httpx.MockTransport`` (or provider stubs for the server
fallback tests), so the suite is hermetic and never touches the network.
"""
import base64
import json
import unittest
from unittest import mock

import httpx

from gemini_web2api import server as gateway_server
from gemini_web2api.cloud import upstream_error_status
from gemini_web2api.config import CONFIG
from gemini_web2api.providers import (
    Provider,
    ProviderError,
    ProviderRegistry,
    ResolvedModel,
    Route,
    get_registry,
    reset_registry,
)
from gemini_web2api.providers.base import (
    CircuitBreaker,
    error_event_details,
    error_status_from_payload,
    http_status_of,
    is_caller_error,
    is_retryable,
    parse_positive_seconds,
    retry_after_from_error_payload,
    retry_after_from_headers,
    retry_after_header_value,
    retry_after_seconds,
    retry_delay,
)
from gemini_web2api.providers.gemini_api import GeminiApiProvider
from gemini_web2api.providers.openai_compat import OpenAICompatibleProvider

try:
    from tests._gateway_harness import GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import GatewayHarnessMixin

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class StatusError(RuntimeError):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class StubProvider(Provider):
    def __init__(self, name, configured=True, model_ids=(), generated="ok",
                 generate_error=None, stream_chunks=None, stream_error=None,
                 stream_error_after=None):
        self.name = name
        self.configured = configured
        self.model_ids = list(model_ids)
        self.generated = generated
        self.generate_error = generate_error
        self.stream_chunks = list(stream_chunks or [])
        self.stream_error = stream_error
        self.stream_error_after = stream_error_after
        self.calls = []
        self.models_calls = 0
        self.stream_closed = False

    def is_configured(self):
        return self.configured

    def models(self):
        self.models_calls += 1
        return {
            mid: {
                "id": mid,
                "owned_by": self.name,
                "description": f"{self.name} model",
                "provider": self.name,
                "capabilities": {"streaming": True},
            }
            for mid in self.model_ids
        }

    def supports_model(self, model):
        return self.configured and model in self.model_ids

    def generate(self, model, prompt, images=None):
        self.calls.append(("generate", model, prompt, images))
        if self.generate_error is not None:
            raise self.generate_error
        return self.generated

    def generate_stream(self, model, prompt, images=None):
        self.calls.append(("stream", model, prompt, images))
        try:
            if self.stream_error is not None:
                raise self.stream_error
            for chunk in self.stream_chunks:
                yield chunk
            if self.stream_error_after is not None:
                raise self.stream_error_after
        finally:
            self.stream_closed = True


def json_response(payload, status=200, headers=None):
    return httpx.Response(status, json=payload, headers=headers)


def sse_response(lines, status=200):
    body = "".join(f"data: {line}\n\n" for line in lines).encode("utf-8")
    return httpx.Response(
        status, content=body, headers={"content-type": "text/event-stream"})


class CircuitBreakerTests(unittest.TestCase):
    def test_threshold_cooldown_probe_and_success_reset(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=10,
                                 clock=clock)
        self.assertTrue(breaker.allow("api"))
        self.assertFalse(breaker.is_open("api"))

        breaker.record_failure("api")
        self.assertTrue(breaker.allow("api"))
        breaker.record_failure("api")
        self.assertFalse(breaker.allow("api"))
        self.assertTrue(breaker.is_open("api"))
        self.assertEqual(breaker.snapshot("api"), {
            "state": "open", "failures": 2, "retry_after_sec": 10})

        clock.advance(4)
        self.assertEqual(breaker.snapshot("api")["retry_after_sec"], 6)
        clock.advance(6)
        self.assertTrue(breaker.allow("api"))  # half-open probe admitted

        breaker.record_failure("api")  # failed probe re-opens immediately
        self.assertFalse(breaker.allow("api"))
        self.assertEqual(breaker.snapshot("api")["retry_after_sec"], 10)

        clock.advance(10)
        breaker.record_success("api")
        self.assertTrue(breaker.allow("api"))
        self.assertEqual(breaker.snapshot("api"), {
            "state": "closed", "failures": 0, "retry_after_sec": 0})

    def test_failure_counters_and_states_are_per_provider(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=5,
                                 clock=FakeClock())
        breaker.record_failure("web")
        self.assertFalse(breaker.allow("web"))
        self.assertTrue(breaker.allow("api"))
        breaker.record_success("web")
        self.assertTrue(breaker.allow("web"))
        self.assertEqual(breaker.snapshot("web")["failures"], 0)

    def test_reset_clears_every_provider(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60,
                                 clock=FakeClock())
        breaker.record_failure("web")
        breaker.reset()
        self.assertTrue(breaker.allow("web"))
        self.assertEqual(breaker.snapshot("web")["state"], "closed")


class RetryPolicyTests(unittest.TestCase):
    def test_explicit_retryable_flag_overrides_status(self):
        self.assertFalse(is_retryable(ProviderError("bad request", status=500,
                                                    retryable=False)))
        self.assertTrue(is_retryable(ProviderError("retry me", status=400,
                                                   retryable=True)))
        self.assertTrue(is_retryable(TimeoutError("timed out")))
        self.assertTrue(is_retryable(StatusError("limited", 429)))
        self.assertTrue(is_retryable(StatusError("unavailable", 503)))
        self.assertTrue(is_retryable(StatusError("timeout status", 408)))
        self.assertFalse(is_retryable(StatusError("bad request", 400)))
        self.assertFalse(is_retryable(StatusError("forbidden", 403)))

    def test_exponential_backoff_has_bounded_jitter(self):
        with mock.patch.dict(CONFIG, {"retry_delay_sec": 2}, clear=False):
            for attempt, base in ((0, 2.0), (1, 4.0), (2, 8.0)):
                delay = retry_delay(attempt)
                self.assertGreaterEqual(delay, base)
                self.assertLessEqual(delay, base + min(1.0, base * 0.25))
            self.assertLessEqual(retry_delay(10), 31.0)
            self.assertGreaterEqual(retry_delay(10), 30.0)

    def test_retry_after_is_honored_and_capped(self):
        with mock.patch.dict(CONFIG, {"retry_delay_sec": 1}, clear=False):
            explicit = ProviderError("limited", status=429, retryable=True,
                                     retry_after=7)
            self.assertEqual(retry_delay(0, explicit), 7.0)
            huge = ProviderError("limited", status=429, retryable=True,
                                 retry_after=600)
            self.assertEqual(retry_delay(0, huge), 60.0)

            class HeaderError(RuntimeError):
                headers = {"Retry-After": "5"}

            self.assertEqual(retry_delay(0, HeaderError("limited")), 5.0)
            longer_backoff = ProviderError("limited", status=429, retryable=True,
                                           retry_after=3)
            self.assertEqual(retry_delay(3, longer_backoff), 8.0)


class GeminiApiProviderTests(unittest.TestCase):
    def _provider(self, handler, configured_models=("gemini-2.5-pro",),
                  api_key="AIza-test-secret-key"):
        return GeminiApiProvider(
            api_key=api_key,
            base_url="https://gemini.test/",
            configured_models=list(configured_models),
            transport=httpx.MockTransport(handler),
        )

    def test_generate_sends_header_body_and_images_without_key_in_url(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({
                "candidates": [{"content": {"parts": [
                    {"text": "hel"}, {"text": "lo"}]}}]})

        provider = self._provider(handler)
        text = provider.generate("gemini-2.5-pro", "describe", [(PNG, "image/png")])
        self.assertEqual(text, "hello")
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(
            str(request.url),
            "https://gemini.test/v1beta/models/gemini-2.5-pro:generateContent")
        self.assertNotIn("AIza-test-secret-key", str(request.url))
        self.assertEqual(request.headers["x-goog-api-key"], "AIza-test-secret-key")
        body = json.loads(request.content)
        parts = body["contents"][0]["parts"]
        self.assertEqual(parts[0], {"text": "describe"})
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "image/png")
        self.assertEqual(base64.b64decode(parts[1]["inline_data"]["data"]), PNG)

    def test_configured_models_and_missing_key_do_no_network(self):
        def handler(_request):
            raise AssertionError("network must not be called")

        provider = self._provider(handler, configured_models=["gemini-2.5-pro"])
        self.assertTrue(provider.is_configured())
        self.assertEqual(set(provider.models()), {"gemini-2.5-pro"})
        self.assertTrue(provider.supports_model("gemini-2.5-pro"))
        self.assertFalse(provider.supports_model("gemini-other"))

        missing = self._provider(handler, api_key="")
        self.assertFalse(missing.is_configured())
        self.assertEqual(missing.models(), {})
        self.assertFalse(missing.supports_model("gemini-2.5-pro"))
        with self.assertRaises(ProviderError) as ctx:
            missing.generate("gemini-2.5-pro", "hi")
        self.assertEqual(ctx.exception.status, 503)
        self.assertFalse(ctx.exception.retryable)

    def test_discovery_is_lazy_paginated_cached_and_filters_methods(self):
        clock = FakeClock()
        calls = []

        def handler(request):
            calls.append(dict(request.url.params))
            page = dict(request.url.params).get("pageToken")
            if page is None:
                return json_response({
                    "models": [
                        {"name": "models/gemini-2.5-pro",
                         "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/text-embedding-004",
                         "supportedGenerationMethods": ["embedContent"]},
                        {"name": "models/gemini-2.5-pro-preview",
                         "displayName": "Preview",
                         "supportedGenerationMethods": ["generateContent"]},
                    ],
                    "nextPageToken": "page-2",
                })
            return json_response({
                "models": [{"name": "models/gemini-2.5-flash",
                            "description": "Flash",
                            "supportedGenerationMethods": ["generateContent"]}],
            })

        provider = GeminiApiProvider(
            api_key="AIza-test-secret-key", base_url="https://gemini.test",
            configured_models=[], transport=httpx.MockTransport(handler),
            clock=clock)
        self.assertEqual(calls, [])  # construction performs no discovery

        self.assertTrue(provider.supports_model("gemini-2.5-flash"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].get("pageSize"), "1000")
        self.assertNotIn("pageToken", calls[0])
        self.assertEqual(calls[1].get("pageToken"), "page-2")
        models = provider.models()
        self.assertEqual(set(models), {"gemini-2.5-pro", "gemini-2.5-pro-preview",
                                       "gemini-2.5-flash"})
        self.assertEqual(models["gemini-2.5-flash"]["description"], "Flash")
        self.assertEqual(len(calls), 2)  # cached

        clock.advance(299)
        self.assertTrue(provider.supports_model("gemini-2.5-pro"))
        self.assertEqual(len(calls), 2)
        clock.advance(2)
        self.assertTrue(provider.supports_model("gemini-2.5-pro"))
        self.assertEqual(len(calls), 4)

    def test_discovery_failure_is_empty_and_cached_briefly(self):
        clock = FakeClock()
        calls = []

        def handler(_request):
            calls.append(1)
            return json_response({"error": {"message": "down"}}, status=503)

        provider = GeminiApiProvider(
            api_key="AIza-test-secret-key", base_url="https://gemini.test",
            configured_models=[], transport=httpx.MockTransport(handler),
            clock=clock)
        self.assertEqual(provider.models(), {})
        self.assertEqual(len(calls), 1)
        self.assertEqual(provider.models(), {})
        self.assertEqual(len(calls), 1)
        clock.advance(31)
        self.assertEqual(provider.models(), {})
        self.assertEqual(len(calls), 2)

    def test_retryable_429_is_retried_and_honors_retry_after(self):
        calls = []

        def handler(_request):
            calls.append(1)
            if len(calls) == 1:
                return json_response({"error": {"message": "rate limited"}},
                                     status=429, headers={"Retry-After": "7"})
            return json_response({
                "candidates": [{"content": {"parts": [{"text": "recovered"}]}}]})

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3,
                                      "retry_delay_sec": 0.01}, clear=False):
            with mock.patch("gemini_web2api.providers.gemini_api.time.sleep") as sleep:
                text = provider.generate("gemini-2.5-pro", "hi")
        self.assertEqual(text, "recovered")
        self.assertEqual(len(calls), 2)
        sleep.assert_called_once_with(7.0)

    def test_nonretryable_400_is_not_retried(self):
        calls = []

        def handler(_request):
            calls.append(1)
            return json_response({"error": {"message": "invalid argument"}},
                                 status=400)

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            with mock.patch("gemini_web2api.providers.gemini_api.time.sleep") as sleep:
                with self.assertRaises(ProviderError) as ctx:
                    provider.generate("gemini-2.5-pro", "hi")
        self.assertEqual(ctx.exception.status, 400)
        self.assertFalse(ctx.exception.retryable)
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_empty_and_blocked_responses_are_errors_not_success(self):
        def empty(_request):
            return json_response({"candidates": [{"content": {"parts": []}}]})

        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            provider = self._provider(empty)
            with self.assertRaises(ProviderError) as ctx:
                provider.generate("gemini-2.5-pro", "hi")
        self.assertEqual(ctx.exception.status, 502)
        self.assertFalse(ctx.exception.retryable)
        self.assertIn("empty", str(ctx.exception))

        def blocked(_request):
            return json_response({"promptFeedback": {"blockReason": "SAFETY"}})

        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            provider = self._provider(blocked)
            with self.assertRaises(ProviderError) as ctx:
                provider.generate("gemini-2.5-pro", "hi")
        self.assertIn("blocked", str(ctx.exception))
        self.assertFalse(ctx.exception.retryable)

    def test_stream_uses_alt_sse_and_joins_text_parts(self):
        requests = []

        def handler(request):
            requests.append(request)
            return sse_response([
                json.dumps({"candidates": [{"content": {"parts": [{"text": "hel"}]}}]}),
                json.dumps({"candidates": [{"content": {"parts": [
                    {"text": "lo"}, {"text": "!"}]}}]}),
            ])

        provider = self._provider(handler)
        self.assertEqual(list(provider.generate_stream("gemini-2.5-pro", "hi")),
                         ["hel", "lo!"])
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.url.params.get("alt"), "sse")
        self.assertTrue(str(request.url).endswith(
            "/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse"))
        self.assertEqual(request.headers["x-goog-api-key"], "AIza-test-secret-key")

    def test_stream_retries_only_before_first_delta(self):
        calls = []

        def handler(_request):
            calls.append(1)
            if len(calls) == 1:
                return json_response({"error": {"message": "overloaded"}}, status=503)
            return sse_response([
                json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})])

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3,
                                      "retry_delay_sec": 0.01}, clear=False):
            with mock.patch("gemini_web2api.providers.gemini_api.time.sleep"):
                self.assertEqual(list(provider.generate_stream("gemini-2.5-pro", "hi")),
                                 ["ok"])
        self.assertEqual(len(calls), 2)

    def test_stream_malformed_or_empty_data_raises_nonretryable(self):
        cases = {
            "malformed": ["{not-json"],
            "empty": [json.dumps({"candidates": []})],
        }
        for label, lines in cases.items():
            with self.subTest(label=label):
                calls = []

                def handler(_request, lines=lines):
                    calls.append(1)
                    return sse_response(lines)

                provider = self._provider(handler)
                with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
                    with mock.patch(
                            "gemini_web2api.providers.gemini_api.time.sleep") as sleep:
                        with self.assertRaises(ProviderError) as ctx:
                            list(provider.generate_stream("gemini-2.5-pro", "hi"))
                self.assertEqual(ctx.exception.status, 502)
                self.assertFalse(ctx.exception.retryable)
                self.assertEqual(len(calls), 1)
                sleep.assert_not_called()


class OpenAICompatibleProviderTests(unittest.TestCase):
    def _provider(self, handler, name="openai_compatible",
                  base_url="https://compat.test/v1/", api_key="sk-test-compat-secret",
                  configured_models=("gpt-test",)):
        return OpenAICompatibleProvider(
            name=name, base_url=base_url, api_key=api_key,
            configured_models=list(configured_models),
            transport=httpx.MockTransport(handler))

    def test_generate_posts_openai_payload_and_bearer_header(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({
                "choices": [{"message": {"role": "assistant", "content": "world"}}]})

        provider = self._provider(handler)
        text = provider.generate("gpt-test", "hello")
        self.assertEqual(text, "world")
        request = requests[0]
        self.assertEqual(str(request.url), "https://compat.test/v1/chat/completions")
        self.assertEqual(request.headers["authorization"],
                         "Bearer sk-test-compat-secret")
        self.assertNotIn("sk-test-compat-secret", str(request.url))
        self.assertEqual(json.loads(request.content), {
            "model": "gpt-test",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": False,
        })

    def test_image_content_is_sent_as_data_url(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({"choices": [{"message": {"content": "seen"}}]})

        provider = self._provider(handler)
        self.assertEqual(provider.generate("gpt-test", "look", [(PNG, "image/png")]),
                         "seen")
        content = json.loads(requests[0].content)["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "look"})
        url = content[1]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(url.split(",", 1)[1]), PNG)

    def test_ollama_normalizes_v1_and_sends_no_auth_or_data_urls(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({"choices": [{"message": {"content": "local"}}]})

        provider = self._provider(handler, name="ollama",
                                  base_url="http://localhost:11434",
                                  api_key="ignored", configured_models=["llava"])
        self.assertEqual(provider.base_url, "http://localhost:11434/v1")
        self.assertEqual(provider.generate("llava", "look", [(PNG, "image/png")]),
                         "local")
        request = requests[0]
        self.assertEqual(str(request.url),
                         "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("authorization", request.headers)
        message = json.loads(request.content)["messages"][0]
        self.assertEqual(message["content"], "look")
        self.assertEqual(message["images"], [base64.b64encode(PNG).decode("ascii")])

        already_v1 = self._provider(
            lambda _r: json_response({}), name="ollama",
            base_url="http://localhost:11434/v1/", api_key="",
            configured_models=["llava"])
        self.assertEqual(already_v1.base_url, "http://localhost:11434/v1")

    def test_unconfigured_provider_does_no_network(self):
        def handler(_request):
            raise AssertionError("network must not be called")

        provider = self._provider(handler, base_url="", api_key="",
                                  configured_models=["gpt-test"])
        self.assertFalse(provider.is_configured())
        self.assertFalse(provider.supports_model("gpt-test"))
        self.assertEqual(provider.models(), {})
        with self.assertRaises(ProviderError) as ctx:
            provider.generate("gpt-test", "hi")
        self.assertEqual(ctx.exception.status, 503)

    def test_retryable_error_then_success(self):
        calls = []

        def handler(_request):
            calls.append(1)
            if len(calls) == 1:
                return json_response({"error": {"message": "try later"}},
                                     status=503, headers={"Retry-After": "2"})
            return json_response({"choices": [{"message": {"content": "recovered"}}]})

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3,
                                      "retry_delay_sec": 0.01}, clear=False):
            with mock.patch("gemini_web2api.providers.openai_compat.time.sleep") as sleep:
                self.assertEqual(provider.generate("gpt-test", "hi"), "recovered")
        self.assertEqual(len(calls), 2)
        sleep.assert_called_once_with(2.0)

    def test_400_is_not_retried(self):
        calls = []

        def handler(_request):
            calls.append(1)
            return json_response({"error": {"message": "bad model"}}, status=400)

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            with mock.patch("gemini_web2api.providers.openai_compat.time.sleep") as sleep:
                with self.assertRaises(ProviderError) as ctx:
                    provider.generate("gpt-test", "hi")
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_malformed_choice_types_are_empty_not_attribute_errors(self):
        self.assertEqual(OpenAICompatibleProvider._extract_message_text(
            {"choices": ["not-a-dict"]}), "")
        self.assertEqual(OpenAICompatibleProvider._extract_delta_text(
            {"choices": [None]}), "")
        self.assertEqual(OpenAICompatibleProvider._extract_delta_text(
            {"choices": [{"delta": "not-a-dict"}]}), "")

        def handler(_request):
            return json_response({"choices": ["not-a-dict"]})

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            with self.assertRaises(ProviderError) as ctx:
                provider.generate("gpt-test", "hi")
        self.assertEqual(ctx.exception.status, 502)
        self.assertFalse(ctx.exception.retryable)

    def test_stream_parses_sse_deltas_and_marks_stream_true(self):
        requests = []
        events = [
            json.dumps({"choices": [{"delta": {"content": "hel"}}]}),
            json.dumps({"choices": [{"delta": {"content": "lo"}}]}),
            "[DONE]",
        ]

        def handler(request):
            requests.append(request)
            return sse_response(events)

        provider = self._provider(handler)
        self.assertEqual(list(provider.generate_stream("gpt-test", "hi")), ["hel", "lo"])
        self.assertEqual(str(requests[0].url),
                         "https://compat.test/v1/chat/completions")
        self.assertTrue(json.loads(requests[0].content)["stream"])

    def test_malformed_sse_event_is_nonretryable(self):
        calls = []

        def handler(_request):
            calls.append(1)
            return sse_response([
                json.dumps({"choices": [{"delta": {"content": "A"}}]}),
                "{broken",
            ])

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            with mock.patch(
                    "gemini_web2api.providers.openai_compat.time.sleep") as sleep:
                received = []
                with self.assertRaises(ProviderError) as ctx:
                    for delta in provider.generate_stream("gpt-test", "hi"):
                        received.append(delta)
        self.assertEqual(received, ["A"])
        self.assertEqual(ctx.exception.status, 502)
        self.assertFalse(ctx.exception.retryable)
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_empty_sse_stream_is_error(self):
        def handler(_request):
            return sse_response(["[DONE]"])

        provider = self._provider(handler)
        with mock.patch.dict(CONFIG, {"retry_attempts": 3}, clear=False):
            with self.assertRaises(ProviderError) as ctx:
                list(provider.generate_stream("gpt-test", "hi"))
        self.assertEqual(ctx.exception.status, 502)
        self.assertFalse(ctx.exception.retryable)
        self.assertIn("empty", str(ctx.exception))


class ProviderRegistryTests(unittest.TestCase):
    def test_priority_includes_custom_and_unlisted_providers(self):
        providers = [StubProvider("custom"), StubProvider("alpha"),
                     StubProvider("beta")]
        registry = ProviderRegistry(providers=providers, priority=["beta"])
        self.assertEqual(registry.priority_names, ["beta", "custom", "alpha"])

    def test_web_alias_thinking_and_same_model_fallback_order(self):
        web = StubProvider("gemini_web")
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"])
        compat = StubProvider("openai_compatible", model_ids=["gemini-3.6-flash",
                                                              "gpt-test"])
        registry = ProviderRegistry(
            providers=[web, api, compat],
            priority=["gemini_web", "gemini_api", "openai_compatible"])

        with mock.patch.dict(CONFIG, {"default_provider": None}, clear=False):
            resolved = registry.resolve("gemini-3.6-flash")
            self.assertIsNone(resolved.error)
            self.assertEqual(resolved.name, "gemini-3.6-flash")
            self.assertEqual([r.provider_name for r in resolved.routes],
                             ["gemini_web", "gemini_api", "openai_compatible"])
            self.assertTrue(resolved.is_web)

            think = registry.resolve("gemini-3.5-flash-thinking@think=2")
            self.assertIsNone(think.error)
            self.assertEqual(think.name, "gemini-3.5-flash-thinking")
            self.assertEqual(think.routes[0].model, "gemini-3.5-flash-thinking@think=2")

            gpt = registry.resolve("gpt-test")
            self.assertIsNone(gpt.error)
            self.assertEqual([r.provider_name for r in gpt.routes],
                             ["openai_compatible"])
            self.assertFalse(gpt.is_web)

    def test_default_provider_moves_first_but_priority_otherwise_wins(self):
        web = StubProvider("gemini_web")
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"])
        compat = StubProvider("openai_compatible", model_ids=["gemini-3.6-flash"])
        registry = ProviderRegistry(
            providers=[web, api, compat],
            priority=["gemini_web", "gemini_api", "openai_compatible"])
        with mock.patch.dict(CONFIG, {"default_provider": "gemini_api"}, clear=False):
            resolved = registry.resolve("gemini-3.6-flash")
        self.assertEqual([r.provider_name for r in resolved.routes],
                         ["gemini_api", "gemini_web", "openai_compatible"])

        reverse = ProviderRegistry(
            providers=[web, api, compat],
            priority=["openai_compatible", "gemini_web", "gemini_api"])
        with mock.patch.dict(CONFIG, {"default_provider": None}, clear=False):
            resolved = reverse.resolve("gemini-3.6-flash")
        self.assertEqual([r.provider_name for r in resolved.routes],
                         ["openai_compatible", "gemini_web", "gemini_api"])

    def test_unconfigured_and_wrong_models_never_substitute(self):
        web = StubProvider("gemini_web")
        api = StubProvider("gemini_api", configured=False,
                           model_ids=["gemini-3.6-flash"])
        compat = StubProvider("openai_compatible", model_ids=["gpt-test"])
        registry = ProviderRegistry(
            providers=[web, api, compat],
            priority=["gemini_web", "gemini_api", "openai_compatible"])
        with mock.patch.dict(CONFIG, {"default_provider": None}, clear=False):
            resolved = registry.resolve("gemini-3.6-flash")
            self.assertEqual([r.provider_name for r in resolved.routes],
                             ["gemini_web"])

            alias = registry.resolve("gemini-3.5-flash")
            self.assertEqual([r.provider_name for r in alias.routes],
                             ["gemini_web"])

            unknown = registry.resolve("gpt-4o")
            self.assertIsNotNone(unknown.error)
            self.assertEqual(unknown.routes, ())
            self.assertIn("Unknown model", unknown.error)

            bad_think = registry.resolve("gemini-3.6-flash@think=9")
            self.assertIsNotNone(bad_think.error)
            self.assertIn("Invalid think level", bad_think.error)

            only_compat = registry.resolve("gpt-test")
            self.assertEqual([r.provider_name for r in only_compat.routes],
                             ["openai_compatible"])

    def test_registry_without_web_provider_resolves_without_key_error(self):
        custom = StubProvider("custom", model_ids=["custom-model"])
        registry = ProviderRegistry(providers=[custom], priority=["custom"])
        with mock.patch.dict(CONFIG, {"default_provider": None}, clear=False):
            missing_web_model = registry.resolve("gemini-3.6-flash")
            self.assertIsNotNone(missing_web_model.error)
            self.assertEqual(missing_web_model.routes, ())
            own = registry.resolve("custom-model")
            self.assertIsNone(own.error)
            self.assertEqual([r.provider_name for r in own.routes], ["custom"])
        self.assertNotIn("gemini-3.6-flash", registry.catalog())
        self.assertIn("custom-model", registry.catalog())

    def test_catalog_dedupes_models_and_summary_performs_no_discovery(self):
        web = StubProvider("gemini_web")
        api = StubProvider("gemini_api", model_ids=["shared", "api-only"])
        compat = StubProvider("openai_compatible",
                              model_ids=["shared", "compat-only"])
        ollama = StubProvider("ollama", configured=False, model_ids=["llama-only"])
        registry = ProviderRegistry(
            providers=[web, api, compat, ollama],
            priority=["gemini_web", "gemini_api", "openai_compatible", "ollama"])

        catalog = registry.catalog()
        self.assertIn("gemini-3.6-flash", catalog)
        self.assertEqual(catalog["shared"]["providers"],
                         ["gemini_api", "openai_compatible"])
        self.assertIn("api-only", catalog)
        self.assertIn("compat-only", catalog)
        self.assertNotIn("llama-only", catalog)

        api.models_calls = 0
        compat.models_calls = 0
        summary = registry.provider_summary()
        self.assertEqual([item["name"] for item in summary],
                         ["gemini_web", "gemini_api", "openai_compatible", "ollama"])
        configured = {item["name"]: item["configured"] for item in summary}
        self.assertEqual(configured, {
            "gemini_web": True, "gemini_api": True,
            "openai_compatible": True, "ollama": False})
        self.assertTrue(all(item["available"] for item in summary[:3]))
        self.assertFalse(summary[3]["available"])
        self.assertEqual(api.models_calls, 0)
        self.assertEqual(compat.models_calls, 0)

    def test_registry_is_cached_and_rebuilt_when_config_changes(self):
        self.addCleanup(reset_registry)
        reset_registry()
        with mock.patch.dict(CONFIG, {
            "provider_priority": ["gemini_web", "gemini_api",
                                  "openai_compatible", "ollama"],
        }, clear=False):
            first = get_registry()
            second = get_registry()
            self.assertIs(first, second)
            with mock.patch.dict(CONFIG, {"provider_priority": ["ollama"]},
                                 clear=False):
                third = get_registry()
                self.assertIsNot(first, third)
                self.assertEqual(third.priority_names[0], "ollama")
                self.assertEqual(set(third.priority_names),
                                 {"gemini_web", "gemini_api",
                                  "openai_compatible", "ollama"})
        reset_registry()


def sse_events(raw):
    events = []
    for line in raw.decode("utf-8").splitlines():
        if line.startswith("data: "):
            payload = line[6:]
            if payload == "[DONE]":
                events.append("[DONE]")
            else:
                events.append(json.loads(payload))
    return events


class ProviderServerFallbackTests(GatewayHarnessMixin, unittest.TestCase):
    def _registry(self, web, api, priority=None, breaker=None):
        return ProviderRegistry(
            providers=[p for p in (web, api) if p is not None],
            priority=list(priority or ["gemini_web", "gemini_api"]),
            breaker=breaker)

    def _config(self, **overrides):
        values = {
            "enable_provider_fallback": True,
            "enable_streaming": True,
            "enable_tool_calling": True,
            "default_provider": None,
        }
        values.update(overrides)
        return mock.patch.dict(CONFIG, values, clear=False)

    def _chat(self, stream=False):
        return {"model": "gemini-3.6-flash", "stream": stream,
                "messages": [{"role": "user", "content": "hi"}]}

    def test_chat_falls_back_after_primary_empty_response(self):
        web = StubProvider("gemini_web", generated="   ")
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated="genuine api answer")
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "genuine api answer")
        self.assertEqual(len(web.calls), 1)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(web.calls[0][1], "gemini-3.6-flash")
        self.assertEqual(api.calls[0][1], "gemini-3.6-flash")
        self.assertEqual(registry.breaker.snapshot("gemini_web")["failures"], 1)

    def test_chat_never_fabricates_success_when_every_provider_is_empty(self):
        web = StubProvider("gemini_web", generated="")
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated=" \n ")
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 502)
        self.assertIn("empty response", body["error"]["message"])
        self.assertEqual(len(web.calls), 1)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(registry.breaker.snapshot("web")["failures"], 0)
        self.assertEqual(registry.breaker.snapshot("gemini_web")["failures"], 1)
        self.assertEqual(registry.breaker.snapshot("gemini_api")["failures"], 1)

    def test_fallback_disabled_does_not_call_second_provider(self):
        web = StubProvider("gemini_web", generate_error=ProviderError(
            "rate limited", status=429, retryable=True, retry_after=7))
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated="should not be used")
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config(enable_provider_fallback=False):
                status, headers, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 429)
        self.assertIn("rate limited", body["error"]["message"])
        self.assertEqual(headers.get("Retry-After"), "7")
        self.assertEqual(len(web.calls), 1)
        self.assertEqual(api.calls, [])

    def test_empty_primary_stream_falls_back_before_sse_headers(self):
        web = StubProvider("gemini_web", stream_chunks=[])
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           stream_chunks=["fallback ", "stream"])
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, headers, _, raw = self.post_json(
                    "/v1/chat/completions", self._chat(stream=True),
                    headers=self.auth())
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = sse_events(raw)
        self.assertEqual(events[-1], "[DONE]")
        content = "".join(
            event["choices"][0]["delta"].get("content", "")
            for event in events if event != "[DONE]")
        self.assertEqual(content, "fallback stream")
        self.assertEqual(events[-2]["choices"][0]["finish_reason"], "stop")
        self.assertEqual([call[0] for call in web.calls], ["stream"])
        self.assertEqual([call[0] for call in api.calls], ["stream"])

    def test_all_empty_streams_return_502_json_not_200_sse(self):
        web = StubProvider("gemini_web", stream_chunks=[])
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           stream_chunks=[])
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, headers, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(stream=True),
                    headers=self.auth())
        self.assertEqual(status, 502)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertIn("empty stream", body["error"]["message"])
        self.assertEqual(len(web.calls), 1)
        self.assertEqual(len(api.calls), 1)

    def test_midstream_failure_surfaces_error_without_fallback_or_done(self):
        web = StubProvider("gemini_web", stream_chunks=["partial"],
                           stream_error_after=RuntimeError("upstream reset"))
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           stream_chunks=["must not appear"])
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, headers, _, raw = self.post_json(
                    "/v1/chat/completions", self._chat(stream=True),
                    headers=self.auth())
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = sse_events(raw)
        errors = [event for event in events
                  if isinstance(event, dict) and "error" in event]
        self.assertEqual(len(errors), 1)
        self.assertIn("upstream error", errors[0]["error"]["message"])
        self.assertNotIn("[DONE]", events)
        self.assertNotIn("must not appear", raw.decode("utf-8"))
        content_events = [event for event in events
                          if isinstance(event, dict) and "choices" in event
                          and event["choices"][0].get("finish_reason")]
        self.assertEqual(content_events, [])
        self.assertEqual([call[0] for call in web.calls], ["stream"])
        self.assertEqual(api.calls, [])

    def test_responses_endpoint_uses_same_fallback_and_rejects_empty(self):
        web = StubProvider("gemini_web",
                           generate_error=ProviderError("down", status=503))
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated="responses answer")
        registry = self._registry(web, api)
        payload = {"model": "gemini-3.6-flash", "input": "hello"}
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/responses", payload, headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["output"][0]["content"][0]["text"],
                         "responses answer")
        self.assertEqual(len(api.calls), 1)

        empty = StubProvider("gemini_web", generated="")
        empty_api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                                 generated="")
        empty_registry = self._registry(empty, empty_api)
        with mock.patch.object(gateway_server, "get_registry",
                               return_value=empty_registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/responses", payload, headers=self.auth())
        self.assertEqual(status, 502)
        self.assertIn("empty response", body["error"]["message"])

    def test_caller_error_stops_fallback_without_breaker_penalty(self):
        web = StubProvider("gemini_web", generate_error=ProviderError(
            "unsupported tool schema", status=422))
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated="must not be used")
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 422)
        self.assertIn("unsupported tool schema", body["error"]["message"])
        self.assertEqual(api.calls, [])
        self.assertEqual(registry.breaker.snapshot("gemini_web")["failures"], 0)

    def test_auth_error_is_not_a_caller_error_and_falls_back(self):
        web = StubProvider("gemini_web", generate_error=ProviderError(
            "bad upstream key", status=401))
        api = StubProvider("gemini_api", model_ids=["gemini-3.6-flash"],
                           generated="fallback answer")
        registry = self._registry(web, api)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "fallback answer")
        self.assertEqual(registry.breaker.snapshot("gemini_web")["failures"], 1)

    def test_whitespace_model_id_routes_to_the_same_model(self):
        web = StubProvider("gemini_web", generated="trimmed route")
        registry = self._registry(web, None)
        payload = dict(self._chat(), model="  gemini-3.6-flash  ")
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, _, body, _ = self.post_json(
                    "/v1/chat/completions", payload, headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "trimmed route")
        self.assertEqual(web.calls[0][1], "gemini-3.6-flash")

    def test_503_without_retry_metadata_has_no_retry_after_header(self):
        web = StubProvider("gemini_web", generate_error=ProviderError(
            "temporarily down", status=503, retryable=True))
        registry = self._registry(web, None)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config(enable_provider_fallback=False):
                status, headers, _, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 503)
        self.assertNotIn("Retry-After", headers)

    def test_503_with_retry_metadata_emits_retry_after_header(self):
        web = StubProvider("gemini_web", generate_error=ProviderError(
            "temporarily down", status=503, retryable=True, retry_after=12.2))
        registry = self._registry(web, None)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config(enable_provider_fallback=False):
                status, headers, _, _ = self.post_json(
                    "/v1/chat/completions", self._chat(), headers=self.auth())
        self.assertEqual(status, 503)
        self.assertEqual(headers.get("Retry-After"), "13")

    def test_non_text_stream_delta_is_an_inband_error_not_done(self):
        web = StubProvider("gemini_web", stream_chunks=["partial", 42])
        registry = self._registry(web, None)
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            with self._config():
                status, headers, _, raw = self.post_json(
                    "/v1/chat/completions", self._chat(stream=True),
                    headers=self.auth())
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = sse_events(raw)
        errors = [event for event in events
                  if isinstance(event, dict) and "error" in event]
        self.assertEqual(len(errors), 1)
        self.assertIn("non-text stream delta", errors[0]["error"]["message"])
        self.assertNotIn("[DONE]", events)
        self.assertEqual(web.stream_closed, True)

    def test_closing_started_stream_closes_provider_generator(self):
        web = StubProvider("gemini_web", stream_chunks=["a", "b", "c"])
        api = StubProvider("gemini_api")
        registry = self._registry(web, api)
        resolved = ProviderRegistry(
            providers=[web, api], priority=["gemini_web"],
            breaker=registry.breaker).resolve("gemini-3.6-flash")
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            gen, first = gateway_server._start_provider_stream(
                resolved, "hi", None)
        self.assertEqual(first, "a")
        self.assertEqual(web.stream_closed, False)
        gateway_server._close_stream(gen)
        self.assertEqual(web.stream_closed, True)

    def test_client_disconnect_is_neither_success_nor_failure(self):
        web = StubProvider("gemini_web", stream_chunks=["a", "b"])
        api = StubProvider("gemini_api")
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60)
        registry = self._registry(web, api, breaker=breaker)
        breaker.record_failure("gemini_web")
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            gen = gateway_server._tracked_remainder(
                web.generate_stream("gemini-3.6-flash", "hi"), "gemini_web")
            self.assertEqual(next(gen), "a")
            gen.close()  # client went away mid-stream
        snap = breaker.snapshot("gemini_web")
        self.assertEqual(snap["failures"], 1)  # no success reset, no extra failure
        self.assertEqual(snap["state"], "open")
        self.assertEqual(web.stream_closed, True)

    def test_completed_stream_records_success(self):
        web = StubProvider("gemini_web", stream_chunks=["a", "b"])
        api = StubProvider("gemini_api")
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60)
        registry = self._registry(web, api, breaker=breaker)
        breaker.record_failure("gemini_web")
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            list(gateway_server._tracked_remainder(
                web.generate_stream("gemini-3.6-flash", "hi"), "gemini_web"))
        snap = breaker.snapshot("gemini_web")
        self.assertEqual(snap["failures"], 0)
        self.assertEqual(snap["state"], "closed")

    def test_model_detail_routes_for_openai_and_google_paths(self):
        web = StubProvider("gemini_web")
        web.models = lambda: {
            "gemini-3.6-flash": {
                "id": "gemini-3.6-flash", "created": 0, "owned_by": "google",
                "description": "All-around model (Gemini 3.6 Flash)",
                "providers": ["gemini_web"],
                "capabilities": {"streaming": True},
            }
        }
        web.models_calls = 0

        class CatalogRegistry:
            breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60)
            priority_names = ["gemini_web"]

            def catalog(self):
                return web.models()

            def resolve(self, requested):
                raise AssertionError("not used")

        registry = CatalogRegistry()
        with mock.patch.object(gateway_server, "get_registry", return_value=registry):
            status, _, body = self.get_json("/v1/models/gemini-3.6-flash",
                                            headers=self.auth())
            self.assertEqual(status, 200)
            self.assertEqual(body["id"], "gemini-3.6-flash")
            self.assertEqual(body["providers"], ["gemini_web"])

            status, _, body = self.get_json("/v1/models/gemini-3.6-flash/extra",
                                            headers=self.auth())
            self.assertEqual(status, 404)

            status, _, body = self.get_json("/v1beta/models/gemini-3.6-flash",
                                            headers=self.auth())
            self.assertEqual(status, 200)
            self.assertEqual(body["name"], "models/gemini-3.6-flash")

            status, _, body = self.get_json("/v1beta/models/missing-model",
                                            headers=self.auth())
            self.assertEqual(status, 404)
            self.assertIn("error", body)


class StatusNormalizationTests(unittest.TestCase):
    def test_http_status_of_rejects_bool_and_bad_values(self):
        self.assertIsNone(http_status_of(ProviderError("x", status=True)))
        self.assertIsNone(http_status_of(ProviderError("x", status=42)))
        self.assertEqual(http_status_of(ProviderError("x", status=429)), 429)
        err = RuntimeError("x")
        err.status_code = 503
        self.assertEqual(http_status_of(err), 503)
        self.assertIsNone(http_status_of(RuntimeError("x")))

    def test_caller_error_classification(self):
        for status in (400, 413, 422):
            self.assertTrue(is_caller_error(ProviderError("x", status=status)))
        for status in (401, 403, 408, 429, 500, 502, 503, 504):
            self.assertFalse(is_caller_error(ProviderError("x", status=status)))
        self.assertFalse(is_caller_error(TimeoutError("timed out")))

    def test_retry_after_precedence_and_validation(self):
        class Explicit:
            retry_after = 2.5
            headers = {"Retry-After": "9"}

        self.assertEqual(retry_after_seconds(Explicit()), 2.5)
        self.assertEqual(retry_after_header_value(Explicit()), "3")

        class InvalidExplicit:
            retry_after = 0
            headers = {"Retry-After": "4"}

        self.assertEqual(retry_after_seconds(InvalidExplicit()), 4.0)

        for bad in (True, -1, float("nan"), float("inf"), "soon", 0):
            class Bad:
                pass
            instance = Bad()
            instance.retry_after = bad
            instance.headers = {"Retry-After": "6"}
            self.assertEqual(retry_after_seconds(instance), 6.0)

        class HttpDate:
            headers = {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}

        self.assertIsNone(retry_after_seconds(HttpDate()))
        self.assertIsNone(retry_after_from_headers({"Retry-After": "0"}))
        self.assertEqual(retry_after_from_headers({"retry-after": "7"}), 7.0)

    def test_header_value_caps_and_ceils(self):
        class Limited:
            retry_after = 12.2

        self.assertEqual(retry_after_header_value(Limited()), "13")
        self.assertEqual(retry_after_header_value(Limited(), max_seconds=10), "10")

    def test_parse_positive_seconds_rejects_bool_zero_and_garbage(self):
        self.assertIsNone(parse_positive_seconds(True))
        self.assertIsNone(parse_positive_seconds(0))
        self.assertIsNone(parse_positive_seconds("0"))
        self.assertIsNone(parse_positive_seconds("abc"))
        self.assertEqual(parse_positive_seconds("1.5"), 1.5)

    def test_error_status_from_payload_tokens_numeric_and_hints(self):
        self.assertEqual(error_status_from_payload(
            {"status": "RESOURCE_EXHAUSTED"}), 429)
        self.assertEqual(error_status_from_payload({"code": 429}), 429)
        self.assertEqual(error_status_from_payload(
            {"code": "RATE_LIMIT_EXCEEDED"}), 429)
        self.assertEqual(error_status_from_payload(
            {"message": "You exceeded your current quota"}), 429)
        self.assertEqual(error_status_from_payload(
            {"message": "request deadline exceeded"}), 504)
        self.assertEqual(error_status_from_payload(
            {"message": "service overloaded"}), 503)
        self.assertIsNone(error_status_from_payload({"message": "kaboom"}))

    def test_error_event_details_statuses_retryable_and_retry_after(self):
        status, retryable, _ = error_event_details(
            {"status": "RESOURCE_EXHAUSTED"})
        self.assertEqual((status, retryable), (429, True))

        status, retryable, _ = error_event_details(
            {"code": 400, "status": "INTERNAL"})
        self.assertEqual((status, retryable), (400, False))

        status, retryable, _ = error_event_details({"message": "model overloaded"})
        self.assertEqual((status, retryable), (503, True))

        status, retryable, _ = error_event_details({"message": "mystery"})
        self.assertEqual((status, retryable), (502, True))

        status, retryable, _ = error_event_details(
            {"message": "timed out waiting"}, headers={"Retry-After": "9"})
        self.assertEqual((status, retryable), (504, True))

        _, _, retry_after = error_event_details(
            {"status": "RESOURCE_EXHAUSTED", "retry_after": "5"})
        self.assertEqual(retry_after, 5.0)

        _, _, retry_after = error_event_details({
            "status": "RESOURCE_EXHAUSTED",
            "details": [{"retryDelay": "3.5s"}]})
        self.assertEqual(retry_after, 3.5)

        _, _, retry_after = error_event_details(
            {"status": "RESOURCE_EXHAUSTED"},
            headers={"Retry-After": "9"})
        self.assertEqual(retry_after, 9.0)

    def test_upstream_error_status_mapping(self):
        self.assertEqual(upstream_error_status(TimeoutError("x"))[0], 504)
        self.assertEqual(upstream_error_status(
            ProviderError("slow", status=408))[0], 504)
        self.assertEqual(upstream_error_status(
            ProviderError("limited", status=429))[0], 429)
        self.assertEqual(upstream_error_status(
            ProviderError("unavailable", status=503))[0], 503)
        self.assertEqual(upstream_error_status(
            ProviderError("bad", status=400))[0], 400)
        self.assertEqual(upstream_error_status(
            ProviderError("too big", status=413))[0], 413)
        self.assertEqual(upstream_error_status(
            ProviderError("denied", status=401))[0], 502)
        status, message = upstream_error_status(
            ProviderError("denied", status=401))
        self.assertIn("upstream error", message)

    def test_retry_after_from_error_payload_rejects_http_dates(self):
        self.assertIsNone(retry_after_from_error_payload(
            {"retry_after": "Wed, 21 Oct 2015 07:28:00 GMT"}))
        self.assertEqual(retry_after_from_error_payload({"retryAfter": 3}), 3.0)


if __name__ == "__main__":
    unittest.main()
