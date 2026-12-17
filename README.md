# Aix Gemini Gateway

<p align="center">
  <img src="logo.png" width="200" alt="gemini-web2api logo">
</p>

A secure, cloud-deployable, OpenAI-compatible API gateway for Gemini,
built on the open-source [gemini-web2api](https://github.com/Sophomoresty/gemini-web2api)
project and packaged for one-click deployment on [Render](https://render.com).

> Upstream: `Sophomoresty/gemini-web2api` @ `2bb988bfcbb82a7fab5d2c99aa5560ff40d64f7e`
> Licence: MIT (see [LICENSE](LICENSE) — upstream notice preserved).
> The verbatim upstream README is kept as [README.upstream.md](README.upstream.md).
> This project is not affiliated with Google. Using Gemini's web interface
> through automation may be restricted or blocked by Google at any time;
> honourable use is your responsibility (see [SECURITY.md](SECURITY.md)).

After deployment your own computer does **not** need to stay on. Any
OpenAI-compatible client can use the public HTTPS URL with your gateway key:

```
Base URL:  https://<your-service>.onrender.com/v1
API Key:   sk-aix-<your-secure-gateway-key>
Model:     gemini-3.5-flash-thinking
```

## What changed vs upstream

| Area | Upstream | Aix Gemini Gateway |
|---|---|---|
| Entry point | Duplicated single file + package (diverged) | One canonical package (`gemini_web2api/`); `gemini_web2api.py` is a launcher, `python -m gemini_web2api` equivalent |
| Port binding | `8081` / `--port` | `--port` > `$PORT` > config > `8081`; binds `0.0.0.0` |
| Auth | Optional if `api_keys` empty | Mandatory in production: constant-time Bearer/`x-api-key`/`?key=` checks on **all** `/v1*` routes; startup fails without a key |
| Health | `GET /` only | Public `GET /health`, `GET /ready`, `GET /` service info |
| Limits | Unbounded threads/body | Per-key rate limit, max concurrency, max body size, upstream timeouts + bounded exponential-backoff retries (no retry after a partial stream or a definitive upstream rejection) |
| CORS | `Access-Control-Allow-Origin: *` always | Deny by default; only `ALLOWED_ORIGINS` you configure |
| Errors | Ad-hoc shapes, raw exception text | OpenAI/Google-shaped, sanitised errors (400/401/403/404/413/422/429/500/502/503/504); unknown models → 404 instead of silently serving Flash; `Retry-After` only when the upstream actually sent one |
| Providers | Gemini web only | Pluggable providers — `gemini_web`, official `gemini_api`, `openai_compatible`, `ollama` — with priority routing, opt-in fallback (same model only), circuit breaker, and honest readiness reporting |
| Deploy | Local `python gemini_web2api.py` | `render.yaml` Blueprint, hardened non-root `Dockerfile`, `.env.example`, deployment/testing/client docs |
| Logging | Request line incl. `?key=` | Query strings and secrets redacted; prompt contents never logged (lengths only) |

Feature behaviour (Gemini web protocol conversion, streaming, tool-call
parsing, Responses API, Google-native `/v1beta` routes, multimodal image
input) is preserved from upstream — nothing is mocked in the server itself.

## Quick start — Render (recommended)

1. Push this repo to **your own** GitHub repository (see [DEPLOYMENT.md](DEPLOYMENT.md) for exact steps).
2. Generate a key: `python scripts/generate_api_key.py`
3. Render → New → Blueprint → connect the repo → paste the key when prompted.
4. Wait for deploy, open `https://<service>.onrender.com/health`, then run:
   `python scripts/live_test.py` with `GATEWAY_BASE_URL` / `GATEWAY_API_KEY` set.

Full beginner guide (24 steps, incl. PowerShell): **[DEPLOYMENT.md](DEPLOYMENT.md)**.
API reference: **[API_DOCUMENTATION.md](API_DOCUMENTATION.md)**.
Security model: **[SECURITY.md](SECURITY.md)**.

## Quick start — local development

```powershell
pip install -r requirements.txt
$env:GATEWAY_API_KEYS = (python scripts/generate_api_key.py)
$env:REQUIRE_API_KEY = "true"
python -u gemini_web2api.py --port 8081
# Base URL: http://localhost:8081/v1
```

Without `REQUIRE_API_KEY`/`APP_ENV=production` and without keys,
local development runs unauthenticated (upstream behaviour) — never
expose such an instance to a network.

## Client configuration

| Field | Value |
|---|---|
| Base URL | `https://<your-service>.onrender.com/v1` |
| API Key | your `sk-aix-...` gateway key |
| Model | e.g. `gemini-3.5-flash-thinking` |

Examples: [Python](examples/python_example.py) ·
[Node.js](examples/node_example.js) · [TypeScript](examples/typescript_example.ts) ·
[curl](examples/curl_example.sh) · [PowerShell](examples/powershell_example.ps1) ·
[OpenCode provider](examples/opencode.json.example)

## Available models (verified against upstream source)

| Model | Notes |
|---|---|
| `gemini-3.7-flash` | Latest Flash naming in upstream |
| `gemini-3.6-flash` | All-around model |
| `gemini-3.5-flash` | **Alias** of `gemini-3.6-flash` (same backend) |
| `gemini-3.5-flash-thinking` | Extended thinking, longest output |
| `gemini-3.5-flash-thinking-lite` | Adaptive thinking depth |
| `gemini-3.1-pro` | ⚠ Needs a Gemini Advanced cookie for real Pro routing; anonymous calls fall back to Flash upstream — the gateway cannot verify which backend answered |
| `gemini-3.1-pro-enhanced` | ⚠ Experimental Pro variant, same cookie caveat |
| `gemini-auto` | Auto model selection |
| `gemini-flash-lite` | Lightweight/fast |

Thinking depth: append `@think=0` (deepest) … `@think=4` (shallowest),
e.g. `gemini-3.5-flash-thinking@think=2`. Unknown model IDs return `404`;
they are never silently substituted. Usage is **not** unlimited — upstream
throttling, plan limits, and your gateway rate limit all apply.

## Docker (alternative to Render's Python runtime)

```bash
docker build -t aix-gemini-gateway .
docker run -d --name aix-gemini-gateway -p 8081:8081 \
  -e GATEWAY_API_KEYS=sk-aix-... \
  -e APP_ENV=production -e REQUIRE_API_KEY=true \
  aix-gemini-gateway
# or: cp .env.example .env  (set a real key) && docker compose -f docker-compose.local.yml up -d --build
```

The image runs as non-root `appuser`, reads `$PORT`, and contains no
secrets (`config.json`/cookies/`.env` are docker-ignored).

## Configuration

Environment variables win over `config.json`; CLI `--port`/`--host`
win over both. Full template: [.env.example](.env.example).

| Variable | Default | Meaning |
|---|---|---|
| `APP_NAME` | `Aix Gemini Gateway` | Display name at `GET /` |
| `APP_ENV` | `development` | `production` ⇒ auth required |
| `HOST` / `PORT` | `0.0.0.0` / `8081` | Bind address (Render injects `PORT`) |
| `GATEWAY_API_KEYS` | — | Comma-separated `sk-aix-...` keys (rotation supported) |
| `REQUIRE_API_KEY` | auto | `true` ⇒ reject unauthenticated `/v1*` |
| `LOG_LEVEL` | `INFO` | `WARNING`+ suppresses request logs |
| `REQUEST_TIMEOUT` | `120`* | Upstream timeout seconds |
| `MAX_RETRIES` | `2`* | Extra attempts after the first (total = N+1) |
| `MAX_CONCURRENT_REQUESTS` | `3` | In-flight inference cap → `503` beyond it |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-key sliding-window limit → `429` (`0` = off) |
| `MAX_REQUEST_BYTES` | `2097152` | Body cap → `413` |
| `ALLOWED_ORIGINS` | *(empty = CORS off)* | Trusted browser origins |
| `ENABLE_STREAMING` / `ENABLE_TOOL_CALLING` | `true` | Feature switches |
| `DEFAULT_PROVIDER` | *(unset)* | Route moved first when configured and supporting the model |
| `PROVIDER_PRIORITY` | `gemini_web,gemini_api,openai_compatible,ollama` | Fallback order (unknown names rejected at startup) |
| `ENABLE_PROVIDER_FALLBACK` | `true` | `false` = first route only |
| `PROVIDER_FAILURE_THRESHOLD` / `PROVIDER_COOLDOWN_SECONDS` | `3` / `60` | Circuit breaker open after N failures, cooldown seconds |
| `CONNECT_TIMEOUT` | `10` | TCP connect timeout seconds |
| `GEMINI_API_KEY` | *(unset)* | Enables the official `gemini_api` provider (header-only auth) |
| `OPENAI_COMPATIBLE_BASE_URL` / `_API_KEY` / `_MODELS` | *(unset)* | Enables the `openai_compatible` provider |
| `OLLAMA_BASE_URL` / `OLLAMA_MODELS` | *(unset)* | Enables the local `ollama` provider |

\* Render blueprint defaults; code defaults preserve upstream config values.

`config.json` (local only, git-ignored) still supports upstream fields
(`gemini_bl`, `auth_user`, `xsrf_token`, `cookie_file`, `proxy`,
`temporary_chats`, …). **Do not upload personal Google session cookies to
cloud hosting** — the cloud deployment is intentionally anonymous-mode;
Pro routing requires a paid-subscription cookie and is a local/self-hosted
option only (see upstream README section in [README.upstream.md](README.upstream.md)).

## Providers and fallback

Requests resolve to a **provider route** per model; only explicitly
configured providers are ever called (nothing dials the network at import
or on `/ready`):

| Provider | Enabled by | Models |
|---|---|---|
| `gemini_web` | always (anonymous Gemini web) | the 9 built-in `gemini-*` ids |
| `gemini_api` | `GEMINI_API_KEY` set | `GEMINI_API_MODELS` (exact ids) |
| `openai_compatible` | `OPENAI_COMPATIBLE_BASE_URL` set | `OPENAI_COMPATIBLE_MODELS` (exact ids) |
| `ollama` | `OLLAMA_BASE_URL` set | `OLLAMA_MODELS` (exact ids) |

- **Order:** `DEFAULT_PROVIDER` (if configured/supported) first, then `PROVIDER_PRIORITY`.
- **Fallback** (`ENABLE_PROVIDER_FALLBACK=true`, default): on a retryable
  provider failure the *same requested model* is tried on the next
  configured route; caller errors (400/413/422) stop immediately without
  penalty; `false` restricts dispatch to the first route.
- **Circuit breaker:** `PROVIDER_FAILURE_THRESHOLD` consecutive failures open
  the provider for `PROVIDER_COOLDOWN_SECONDS`, then half-open probes;
  streaming counts as success only when the stream completes normally.
- Failures surface as `502` (or the mapped 408/429/5xx) — never a fake
  `200`; `/ready` reports each provider's real state.

## Endpoints

`GET /` · `GET /health` · `GET /ready` (public) —
`GET /v1/models` · `POST /v1/chat/completions` · `POST /v1/responses` ·
`GET /v1beta/models` · `POST /v1beta/models/{model}:generateContent` ·
`POST /v1beta/models/{model}:streamGenerateContent` (auth required).
Details: [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest tests/ -q
python scripts/live_test.py   # real inference against your deployment
```

## Limitations (inherited from upstream — read before deploying)

- Depends on Google's Gemini **web** endpoint: Google may throttle, change
  the protocol, or reject cloud/datacenter IPs. A deployed instance can
  therefore be `BLOCKED` upstream even when the gateway itself is healthy —
  `scripts/live_test.py` reports the real outcome.
- `gemini-3.1-pro*` without a paid-subscription cookie falls back to Flash
  upstream; it is not verified Pro output.
- Multi-turn context is simulated by including history in the prompt
  (each upstream call is independent).
- Image upload may require a cookie.
- Render **Free** instances sleep when idle and spin up slowly; see
  [DEPLOYMENT.md](DEPLOYMENT.md) §24 for the legitimate always-on option.
  No keep-alive pinging tricks are used or recommended.

## Licence

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 upstream authors.
Redistribution must include the copyright/permission notice.
