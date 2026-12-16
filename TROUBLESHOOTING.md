# Troubleshooting — Aix Gemini Gateway

Quick index; full deployment steps are in [DEPLOYMENT.md](DEPLOYMENT.md).

## Startup exits immediately

- `ERROR: configuration error: ... GATEWAY_API_KEYS ...` →
  production requires a key. Set `GATEWAY_API_KEYS` (generate with
  `python scripts/generate_api_key.py`) or, for purely local dev,
  `REQUIRE_API_KEY=false`. Keys in production must be ≥16 chars.
- `port must be ... 1..65535` → invalid `PORT`/config port.
- Import error for `httpx` → `pip install -r requirements.txt`, then restart.

## Health vs. inference

- `GET /health` = process alive only (no upstream call). Healthy ≠ models work.
- Real check: `python scripts/live_test.py` → PASS only on a real
  `GATEWAY_CONNECTION_OK` reply. `BLOCKED` with HTTP 502/504 means the
  **upstream Gemini web endpoint** rejected/timed out (common from cloud
  IPs); see DEPLOYMENT §19/§23. Do not circumvent upstream restrictions.

## Auth (401)

Bearer header, `x-api-key`, or `?key=` for `/v1beta`. Keys are
comma-separated in `GATEWAY_API_KEYS`. Remember: header ≫ query string
(URLs get logged by clients/proxies).

## Limits

- 429 → per-key `RATE_LIMIT_PER_MINUTE`; check `Retry-After`.
- 503 → `MAX_CONCURRENT_REQUESTS` in flight; retry/backoff client-side.
- 413 → body > `MAX_REQUEST_BYTES` (default 2 MiB).

## Models

Unknown id → 404 (exact ids: `GET /v1/models`). `gemini-3.5-flash` is an
alias of `gemini-3.6-flash`. `gemini-3.1-pro*` needs a paid-subscription
cookie for real Pro routing (local hosting only — never commit/upload
cookies); anonymous calls fall back to Flash upstream.

## Streaming

SSE requires `stream: true` and an SSE-capable client. Test with
`examples/curl_example.sh`. The server closes the connection at
end-of-stream by design (HTTP/1.0 framing) — proxies must not buffer
(`X-Accel-Buffering: no` is sent).

## Render specifics

- First request after idle on Free = spin-up delay, not an error.
- Manual service creation: start command must use `$PORT`.
- Blueprint prompt for `GATEWAY_API_KEYS` happens once; later changes
  are made in Dashboard → Environment (§22 rotation).
