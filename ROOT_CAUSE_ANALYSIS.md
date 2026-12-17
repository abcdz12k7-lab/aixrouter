# Root Cause Analysis — Aix Gemini Gateway

## 1. Production AI Inference Failures (`502`, `429`, `405`, `google.com/sorry`)

### Observed Symptoms
- `POST https://aixrouter.onrender.com/v1/chat/completions` failed with `HTTP 502` (`upstream error: HTTP Error 429: Too Many Requests`), `HTTP Error 405: Method Not Allowed`, or `302 Found -> https://www.google.com/sorry/index`.
- Local requests from a residential IP succeeded (`GATEWAY_CONNECTION_OK` and OpenCode `app.py` fix), while Render datacenter requests failed.

### Root Causes
1. **Datacenter IP rejection on Gemini Web2API (`gemini.google.com`)**: Google throttles/challenges anonymous `StreamGenerate` requests from Render's datacenter egress with `429 Too Many Requests` and `302` redirects to `https://www.google.com/sorry/index`.
2. **Redirect-to-405 masking**: `gemini.py` previously used `urllib.request.urlopen` (which follows `302` redirects) and `httpx.Client` without explicit `sorry` handling. When `POST .../StreamGenerate` received `302 -> https://www.google.com/sorry/index`, following the redirect caused `google.com/sorry/index` to return `405 Method Not Allowed`.
3. **Single-provider architecture**: Production had only `gemini_web` configured with no official API (`gemini_api`), OpenAI-compatible, or Ollama fallback.

### Resolution
- Added multi-provider routing (`gemini_web2api/providers/`: `gemini_web`, `gemini_api`, `openai_compatible`, `ollama`) with circuit breaking, health tracking, and same-model fallback.
- Added explicit `301/302/303/307/308` redirect detection (`_NoRedirectHandler` and `follow_redirects=False`) in `gemini.py` so `google.com/sorry` redirects raise a non-retryable `UpstreamChallengeError(status=503)` immediately, triggering fallback when another provider is configured.
- Production inference via `gemini_api` requires setting `GEMINI_API_KEY` (and `DEFAULT_MODEL` / `DEFAULT_PROVIDER=gemini_api` if using official Gemini API model IDs like `gemini-2.5-flash`) in the Render Dashboard.

## 2. Gateway HTTP, Security & Concurrency Bugs Found During Audit
- **Missing HTTP 405 handling**: Wrong HTTP methods on known routes returned `404` or HTML `501` instead of OpenAI-compatible JSON `405 Method Not Allowed` with `Allow` header. Fixed in `server.py`.
- **Missing `error.param` and 422 validation**: OpenAI error JSON omitted `"param"`, and invalid `temperature`/`max_tokens`/`stop`/`response_format`/`messages` were not validated. Fixed in `server.py`.
- **Concurrency slot bypass**: `:streamGenerateContent` bypassed `_acquire_slot()`. Fixed in `server.py`.
- **SSRF exposure in `fetch_image_bytes`**: `multimodal.py` checked only `http`/`https` scheme without blocking loopback, private, or cloud metadata (`169.254.169.254`) IPs. Fixed with `is_safe_public_url` and `_SafeRedirectHandler`.
- **Python `RequestsDependencyWarning`**: Global Python 3.13 site-packages had mismatched `requests`/`urllib3`/`charset_normalizer`. The gateway itself only requires `httpx==0.28.1`; running in a clean `.venv` produces zero dependency warnings and `pip check` passes cleanly.
