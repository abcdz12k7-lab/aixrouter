# Aix Gemini Gateway — API Documentation

Base URL (after Render deployment):

```
https://<your-service>.onrender.com/v1
```

Local development: `http://localhost:8081/v1`.

## Authentication

All routes under `/v1` and `/v1beta` require a gateway API key when
authentication is enabled (always in production). Public routes are
`GET /`, `GET /health`, `GET /ready`, and CORS preflight `OPTIONS`.

```http
Authorization: Bearer sk-aix-<your-key>
```

Also accepted (for Google-native clients): `x-api-key:`, `x-goog-api-key:`,
or `?key=<key>` on `/v1beta` routes. Multiple keys may be configured
(comma-separated `GATEWAY_API_KEYS`) for rotation; comparison is
constant-time and keys are never logged (note: prefer the header over
`?key=` — URLs can end up in client/proxy logs).

Missing/invalid key → `401`:

```json
{"error": {"message": "invalid api key", "type": "authentication_error", "code": "invalid_api_key"}}
```

## Endpoints

### `GET /` (public)

```json
{"name": "Aix Gemini Gateway", "status": "running", "version": "1.2.0"}
```

### `GET /health` (public)

Lightweight liveness probe; performs **no** AI/upstream request.

```json
{"status": "healthy"}
```

### `GET /ready` (public)

Readiness without confidential configuration (no keys, no env values):

```json
{"status": "ready", "version": "1.2.0",
 "checks": {"streaming": "httpx", "tool_calling": true}, "uptime_sec": 42}
```

### `GET /v1/models` (auth)

OpenAI model list built from the actual upstream registry:

```json
{"object": "list", "data": [
  {"id": "gemini-3.5-flash-thinking", "object": "model", "created": 1700000000,
   "owned_by": "google", "description": "Deep thinking mode, longest output (~20k chars)"}
]}
```

### `POST /v1/chat/completions` (auth)

OpenAI-compatible. Supports system/user/assistant/tool messages,
multi-turn history (sent upstream as prompt context), `stream: true`
(SSE `data:` chunks ending in `data: [DONE]`), tool calling
(`tools` + `tool_choice`), and Unicode text (e.g. Tamil).

```bash
curl https://<service>.onrender.com/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-aix-..." \
  -d '{"model":"gemini-3.5-flash","messages":[{"role":"user","content":"Hello!"}]}'
```

### `POST /v1/responses` (auth)

OpenAI Responses API shape used by Codex-style clients; supports
`input` (string or items), `instructions`, `tools`, and streaming
event sequences (`response.created` … `response.output_text.delta` …
`response.completed`).

### Google-native routes (auth)

```
GET  /v1beta/models
POST /v1beta/models/{model}:generateContent
POST /v1beta/models/{model}:streamGenerateContent        (SSE)
```

These cannot bypass authentication; errors use Google's shape
(`{"error": {"code": 401, "message": "...", "status": "UNAUTHENTICATED"}}`).

## Models

Verified from upstream `gemini_web2api/models.py` at commit `2bb988b`:

| Model ID | Type | Notes |
|---|---|---|
| `gemini-3.7-flash` | Flash | Newest Flash id upstream |
| `gemini-3.6-flash` | Flash | Default model |
| `gemini-3.5-flash` | **Alias** | Alias of `gemini-3.6-flash` (same backend) |
| `gemini-3.5-flash-thinking` | Thinking (mode 2) | Longest output |
| `gemini-3.5-flash-thinking-lite` | Dynamic thinking | Adaptive depth |
| `gemini-3.1-pro` | Pro (mode 3) | ⚠ Real routing needs Gemini Advanced cookie; anonymous → Flash fallback upstream |
| `gemini-3.1-pro-enhanced` | Pro experimental | ⚠ Same cookie caveat |
| `gemini-auto` | Auto | Upstream auto-selection |
| `gemini-flash-lite` | Flash-Lite | Fastest/lightest |

Thinking-depth suffix `@think=0..4` may be appended to any model
(`gemini-3.5-flash-thinking@think=2`). Unknown IDs → `404` (never
silently substituted with another model). No model is advertised as
unlimited.

`GET /v1/models` lists exactly what is configured: the built-in web ids
plus any model you explicitly enable for `gemini_api`,
`openai_compatible`, or `ollama`. Non-web providers match those ids
exactly; the gateway never claims a capability it was not configured for.

## Errors

| HTTP | Meaning | OpenAI `code` |
|---|---|---|
| 400 | Invalid JSON / empty prompt / bad `think` level / streaming disabled | `invalid_request` |
| 401 | Missing/invalid gateway key | `invalid_api_key` |
| 403 | Access denied | `insufficient_permissions` |
| 404 | Unknown endpoint or unknown model | `not_found` / `model...` message |
| 413 | Body larger than `MAX_REQUEST_BYTES` | `request_too_large` |
| 422 | Unprocessable request (e.g. unsupported tool schema) | `invalid_request` |
| 429 | Per-key rate limit or upstream rate limit (`Retry-After` when known) | `rate_limit_exceeded` |
| 500 | Internal gateway error | `internal_error` |
| 502 | Upstream rejected/failed/empty response | `upstream_error` |
| 503 | At `MAX_CONCURRENT_REQUESTS`, or upstream unavailable (retry shortly) | `service_unavailable` |
| 504 | Upstream timeout | `upstream_timeout` |

Error messages are sanitised/redacted; the gateway never returns `200`
with a fabricated answer when inference failed. Caller errors
(400/413/422) stop provider fallback immediately; retryable upstream
failures (429/5xx/timeouts) fall back to the next configured provider
for the **same model** when `ENABLE_PROVIDER_FALLBACK=true`, then
surface as `502`/`504` (mapped) or the preserved `429`/`503`/`400`/
`413`/`422`. `Retry-After` is echoed only when the upstream actually
sent one (integer seconds, capped).

Streaming failures:

- If the upstream fails **before the first token**, no SSE headers have
  been sent yet; the gateway returns a normal JSON error (`502`/`504`,
  same shape as non-streaming). The client never sees an empty `200`
  event stream. (`/v1/responses` always buffers the upstream call
  before streaming, so its failures are always JSON errors.)
- If the stream breaks **after** content was already sent, the gateway
  emits one final in-band error event and closes the stream without
  `finish_reason: "stop"` and without `data: [DONE]`:
  - `/v1/chat/completions` (`stream: true`):
    `data: {"error": {"message": "...", "type": "server_error", "code": "upstream_error"}}`
  - Google route (`:streamGenerateContent`):
    `data: {"error": {"code": 502, "message": "...", "status": "UNAVAILABLE"}}`

  Clients should treat the answer as incomplete unless the normal
  finish / `[DONE]` sentinel was received.

## Limits & behaviour

- `RATE_LIMIT_PER_MINUTE` per API key (sliding 60 s window).
- `MAX_CONCURRENT_REQUESTS` in-flight inference requests.
- `MAX_REQUEST_BYTES` request body cap (chunked bodies enforced too).
- Upstream retries: bounded exponential backoff honouring `Retry-After`;
  definitive rejections and post-partial-stream failures are **not**
  retried (avoids duplicate inference / spliced answers).
- Provider fallback (`ENABLE_PROVIDER_FALLBACK`) and the circuit breaker
  (`PROVIDER_FAILURE_THRESHOLD` / `PROVIDER_COOLDOWN_SECONDS`) only ever
  move between explicitly configured providers serving the same model id.
  `GET /ready` reports each provider's real state; no network I/O happens
  at import or on `/ready`.
- Conversations are not stored by the gateway; each request is stateless.
  (Data still transits Google's Gemini web service — see SECURITY.md.)

## Client examples

Python / Node / TypeScript / curl / PowerShell / OpenCode:
see the [`examples/`](examples/) directory. For Postman, create a
request with the URLs above, header `Authorization: Bearer sk-aix-...`,
JSON body as in `POST /v1/chat/completions`, and (optionally) save the
key in a Postman environment variable — never hard-code it in a shared
collection.
