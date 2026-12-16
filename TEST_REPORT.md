# Test Report — Aix Gemini Gateway (v1.2.0)

Date: 2026-12-16 / 2026-12-17 · Upstream commit: `2bb988bfcbb82a7fab5d2c99aa5560ff40d64f7e` · Code commit: `ea2cfa8` (+ docs commit)
Environment: Windows, Python 3.13.12, httpx 0.28.1, pytest / unittest-style suites.

## Automated tests

```text
python -m unittest discover -s tests
Ran 78 tests in ~7.4s — OK

python -m pytest tests/ -q
78 passed   (18 upstream tests + 60 gateway tests, 0 skipped, 0 failed)
```

| File | Covers |
|---|---|
| `tests/test_modular_sync.py` (upstream, unmodified) | Gemini payload persistence flags, multimodal parsing, chunked bodies, streaming endpoints, Responses event sequences |
| `tests/test_health.py` | `GET /`, `/health` (public, no upstream call), `/ready`, 404 shape |
| `tests/test_authentication.py` | Missing/invalid/valid keys on `/v1/models`, chat, Responses, `/v1beta/*`; Bearer, `x-api-key`, `?key=`; second (rotated) key |
| `tests/test_models.py` | Real registry (9 models incl. `gemini-3.7-flash`, `gemini-3.1-pro-enhanced`), alias + cookie flags, `@think=0/2/4`, invalid think, unknown model 404 |
| `tests/test_chat_completions.py` | Non-streaming chat, multi-turn/system prompt assembly, Tamil Unicode round-trip, coding question, tool-call parsing into OpenAI shape, invalid/non-object JSON, empty prompt, upstream timeout→504, upstream rejection→502, Responses API, Google `generateContent`, empty upstream→502 |
| `tests/test_streaming.py` | Chat SSE (role chunk, deltas, `[DONE]`), Responses SSE events, Google `streamGenerateContent` SSE; **pre-content upstream failure → JSON `502 upstream_error` / `504 upstream_timeout` (chat) and Google `502 UNAVAILABLE` / `504 DEADLINE_EXCEEDED`, never an empty `200` SSE**; **mid-stream failure → in-band SSE error event with no `finish_reason: "stop"` and no `[DONE]` (chat + Google)** |
| `tests/test_cloud_config.py` | Env-var application, production-without-key validation failure, short-key rejection, rate limiter unit/sliding window, CORS deny-by-default, redaction, HTTP 429 + `Retry-After`, HTTP 413, concurrency 503, **subprocess**: production-no-key exits with code 2, dynamic-`$PORT` startup + `/health` + 401 over the wire + shutdown, Dockerfile/render.yaml static checks |

## Real (live) verification performed locally

Against a locally running gateway (production-mode env, anonymous upstream, this machine's residential egress — **not** Render), no mocks:

| Check | Result |
|---|---|
| Env-only `$PORT` binding (`PORT=18741`, no `--port`) + `GET /health` | PASS |
| `python scripts/live_test.py` (real `gemini-3.5-flash` inference, marker `GATEWAY_CONNECTION_OK`) | **PASS** (exit 0) |
| Real streaming chat (`STREAM_OK`, role → delta → stop → `data: [DONE]`) | PASS (~5.5 s) |
| Real streaming chat after the `ea2cfa8` fix (`"hello"`, ends `data: [DONE]`) | PASS |
| Real `POST /v1/responses` (`RESP_OK`, status completed) | PASS |
| Real tool calling (weather example, 2 turns) | PASS — turn 1 `finish_reason=tool_calls` with parsed `get_current_weather({"city":"Tokyo"})`; turn 2 with `Result from get_current_weather: {...}` answered using the result (21°C sunny). Caveat: the upstream web model occasionally answers a tool prompt with plain text (`finish_reason=stop`, no tool_calls); not retried automatically. |
| OpenCode 1.19.6 config schema (`opencode debug config`) | PASS — `provider.aix-gemini` resolves with `@ai-sdk/openai-compatible`, all 9 models |
| **OpenCode coding-agent test against the local gateway** (isolated sample project `app.py` with `add(a, b): return a - b`; task "Fix the bug…") | **PASS** — `opencode run --pure --auto ... -m aix-gemini/gemini-3.6-flash`, exit 0 in ~33 s; model called `read`, `glob`, `edit` through the gateway, `app.py` changed to `return a + b`, `add(2, 3) == 5` verified, final text "Fixed `add(a, b)` in `app.py` to return `a + b`." |
| OpenCode prompt-size caveat | With this machine's ~400 installed skills, OpenCode's main request system prompt is ~442 KB (`<available_skills>` catalog); Gemini web truncates such prompts before the user message. Running with `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=true` and `OPENCODE_DISABLE_EXTERNAL_SKILLS=true` avoids it. Environment issue, not a gateway bug (gateway forwards content-array prompts correctly). |
| Docker image build/run | NOT TESTED — Docker is not installed on this machine; Dockerfile passed static checks (non-root uid 10001, `$PORT` CMD, slim base); Render's Docker build of the same file succeeded |

## Production verification — Render (`https://aixrouter.onrender.com`)

Against the live deployment (Docker runtime, `APP_ENV=production`, auth enabled, key from the credentials file — never printed):

| Check | Result |
|---|---|
| `GET /health` (public) | **PASS** — 200 |
| `GET /ready` (public) | **PASS** — 200, `"version": "1.2.0"`, `"checks": {"streaming": "httpx", "tool_calling": true}` |
| `GET /v1/models` no key / invalid key | **PASS** — 401 / 401 |
| `GET /v1/models` valid key | **PASS** — 200, all 9 models |
| `GET /v1beta/models` with `x-goog-api-key` | **PASS** — 200, all 9 models |
| Non-stream `POST /v1/chat/completions` (valid key, `gemini-3.6-flash`) | **BLOCKED (upstream)** — 502 JSON `{"error": {"message": "upstream error: HTTP Error 429: Too Many Requests", "type": "server_error", "code": "upstream_error"}}` |
| Streaming `POST /v1/chat/completions` (`stream: true`) after fix | **PASS (failure contract)** — 502 JSON `upstream_error` in ~1.26 s, upstream `302 Found` → `https://www.google.com/sorry/index?...`; no empty `200` SSE |
| Streaming Google `:streamGenerateContent` after fix | **PASS (failure contract)** — 502 JSON `{"error": {"code": 502, "message": "...", "status": "UNAVAILABLE"}}` in ~0.99 s |
| `python scripts/live_test.py` against production | **BLOCKED** — exit code 2, `BLOCKED: HTTP 502 ... upstream error: HTTP Error 429: Too Many Requests` |
| `POST /v1/chat/completions` with tools | **BLOCKED (upstream)** — same 502 |
| OpenCode coding-agent test against production (`aix-gemini/gemini-3.6-flash`) | **BLOCKED (upstream)** — OpenCode `APIError`, statusCode 502, `"upstream error: HTTP Error 405: Method Not Allowed"` at `https://aixrouter.onrender.com/v1/chat/completions`; sample file unchanged |
| Redeploy check | **PASS** — pushing `ea2cfa8` auto-redeployed; `/ready` uptime reset (397 s → 15 s); new streaming error contract observed live |

**Production inference root cause:** Google rejects/throttles Render's datacenter egress with HTTP 429, `302 → google.com/sorry`, and HTTP 405. The gateway reports this honestly as sanitized 502 `upstream_error` / Google `UNAVAILABLE`. Not an application defect; requires a residential/self-hosted gateway or a `--proxy` egress.

## Known limitations affecting live results

- Google's Gemini web endpoint rejects/throttles datacenter (Render) IPs even though local residential egress works; remote inference, remote tool calling, and remote OpenCode agent runs are therefore reported as BLOCKED.
- `gemini-3.1-pro*` anonymous calls fall back to Flash upstream (documented; not presented as verified Pro).
- Render Free instances sleep when idle (first request after idle slow, 30–60 s cold start).
- OpenCode with a very large local skill catalog sends a ~442 KB system prompt that Gemini web truncates; suppress skills for agent runs if the prompt is cut.
