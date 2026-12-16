# Test Report — Aix Gemini Gateway (v1.2.0)

Date: 2026-12-16 · Upstream commit: `2bb988bfcbb82a7fab5d2c99aa5560ff40d64f7e`
Environment: Windows, Python 3.13.12, httpx 0.28.1, pytest (unittest-style suites).

## Automated tests

```text
python -m pytest tests/ -q
74 passed in ~8s   (18 upstream tests + 56 gateway tests, 0 skipped, 0 failed)
```

| File | Covers |
|---|---|
| `tests/test_modular_sync.py` (upstream, unmodified) | Gemini payload persistence flags, multimodal parsing, chunked bodies, streaming endpoints, Responses event sequences |
| `tests/test_health.py` | `GET /`, `/health` (public, no upstream call), `/ready`, 404 shape |
| `tests/test_authentication.py` | Missing/invalid/valid keys on `/v1/models`, chat, Responses, `/v1beta/*`; Bearer, `x-api-key`, `?key=`; second (rotated) key |
| `tests/test_models.py` | Real registry (9 models incl. `gemini-3.7-flash`, `gemini-3.1-pro-enhanced`), alias + cookie flags, `@think=0/2/4`, invalid think, unknown model 404 |
| `tests/test_chat_completions.py` | Non-streaming chat, multi-turn/system prompt assembly, Tamil Unicode round-trip, coding question, tool-call parsing into OpenAI shape, invalid/non-object JSON, empty prompt, upstream timeout→504, upstream rejection→502, Responses API, Google `generateContent`, empty upstream→502 |
| `tests/test_streaming.py` | Chat SSE (role chunk, deltas, `[DONE]`), Responses SSE events, Google `streamGenerateContent` SSE, stream failure termination |
| `tests/test_cloud_config.py` | Env-var application, production-without-key validation failure, short-key rejection, rate limiter unit/sliding window, CORS deny-by-default, redaction, HTTP 429 + `Retry-After`, HTTP 413, concurrency 503, **subprocess**: production-no-key exits with code 2, dynamic-`$PORT` startup + `/health` + 401 over the wire + shutdown, Dockerfile/render.yaml static checks |

## Real (live) verification performed locally

Against a locally running gateway (production-mode env, anonymous
upstream, this machine's residential egress — **not** Render):

| Check | Result |
|---|---|
| Env-only `$PORT` binding (`PORT=18741`, no `--port`) + `GET /health` | PASS |
| `python scripts/live_test.py` (real `gemini-3.5-flash` inference, marker `GATEWAY_CONNECTION_OK`) | **PASS** (exit 0) |
| Real streaming chat (`STREAM_OK`, ends `data: [DONE]`) | PASS |
| Real `POST /v1/responses` (`RESP_OK`, status completed) | PASS |
| Real tool calling (weather example) | **VERIFIED 2026-12-16 (local gateway, anonymous upstream)** — prompt format reworked to concise function signatures; live turn 1 returned `finish_reason=tool_calls` with parsed `get_current_weather({"city":"Tokyo"})`; live turn 2 with `Result from get_current_weather: {...}` returned an answer using the tool result (21°C sunny). Caveat: the upstream web model occasionally answers a tool prompt with a canned refusal sentence; that surfaces as a normal text reply (`finish_reason=stop`, no tool_calls) and is not retried automatically. |
| OpenCode / Codex client against this gateway | NOT TESTED live — provider config schema validated against OpenCode 1.19.6 (`opencode debug config` resolves `provider.aix-gemini` with `@ai-sdk/openai-compatible`); live agent test needs the deployed URL |
| Docker image build/run | NOT TESTED — Docker is not installed on this machine; Dockerfile passed static checks (non-root user, `$PORT` CMD, slim base) |
| Render deployment | NOT TESTED — no GitHub/Render credentials available in this environment; `render.yaml` validated against Render's current Blueprint spec (parsed in tests; `plan: free`, `runtime: python`, `autoDeployTrigger: commit`, `sync: false` secret, `healthCheckPath: /health`) |

## Known limitations affecting live results

- Google's Gemini web endpoint may reject/throttle datacenter (Render)
  IPs even when local egress works. After deploying, run
  `python scripts/live_test.py`; a `BLOCKED` result with HTTP 502/504
  is an upstream/environment limitation, reported as-is.
- `gemini-3.1-pro*` anonymous calls fall back to Flash upstream
  (documented; not presented as verified Pro).
- Render Free instances sleep when idle (first request slow).
