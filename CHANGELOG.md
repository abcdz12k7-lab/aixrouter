# Changelog

## [1.2.1-prod-ready] - 2026-12-18

### Added
- Native function/tool calling (`messages`, `tools`, `tool_choice`, `parallel_tool_calls`, `functionCall`/`functionResponse`) and streaming tool-call deltas in `GeminiApiProvider` and `OpenAICompatibleProvider`, with automatic JSON Schema cleaning (`$schema`, `additionalProperties`, `default`, `title`) for Gemini API.
- `tool_choice="required"` and specific-function enforcement in `server.py` (returns HTTP `422` when a non-native provider fails to produce a tool call instead of falsely returning `finish_reason: "stop"`).
- `aix-auto` smart model alias routing to the healthiest configured provider.
- Detailed provider status classification (`operational`, `challenged`, `rate_limited`, `temporarily_unavailable`, `unconfigured`), `authenticated` flag, and `ai_ready` / `status: "ready" | "degraded"` in `GET /ready`.
- Model capability metadata (`streaming`, `tool_calling`, `vision`, `context_window`, `max_output_tokens`) in `/v1/models` and `/v1/models/{model_id}`.

## [1.2.0-audit] - 2026-12-17

### Added
- Multi-provider architecture (`gemini_web2api/providers/`): `gemini_web`, `gemini_api` (official Google Gemini API), `openai_compatible`, and `ollama` with circuit breaker, connection pooling, and same-model fallback.
- `X-Request-Id` generation/propagation on all HTTP and SSE responses, plus structured latency logging (`req`, `provider`, `model`, `latency_ms`).
- HTTP `405 Method Not Allowed` JSON responses with `Allow` headers for `PUT`/`DELETE`/`PATCH` and wrong-method requests on known routes.
- HTTP `422` validation for `messages`, `temperature`, `max_tokens`/`max_completion_tokens`/`max_output_tokens`, `stop`, and `response_format`, forwarded to providers (`generationConfig` for Gemini API, JSON payload for OpenAI-compatible, stop/JSON handling for Gemini Web).
- SSRF protection (`is_safe_public_url`, `_SafeRedirectHandler`, 10 MB cap) in `gemini_web2api/multimodal.py`.
- Regression test suite `tests/test_audit_fixes.py` and provider test suite `tests/test_providers.py`.

### Fixed
- `gemini_web2api/gemini.py`: Prevented `urllib.request` and `httpx` from following `302` redirects to `google.com/sorry/index` into `405 Method Not Allowed`; raises non-retryable `UpstreamChallengeError(503)` instead.
- `gemini_web2api/gemini.py`: Added thread-safe `_httpx_lock` for `_get_httpx_client()` and respected `connect_timeout_sec`.
- `gemini_web2api/server.py`: Enforced `_acquire_slot()` on `:streamGenerateContent`; included `"param"` in OpenAI error payloads.
