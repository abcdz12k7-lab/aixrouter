# Aix Gemini Gateway — Security

## Threat model (brief)

This service exposes an upstream obtained **without** a Google API key
(an upstream-chosen anonymous mode). What must be protected is:

1. Your gateway API key(s) — whoever has one can spend your rate budget
   and reach the upstream through your deployment.
2. Your deployment's availability — rate/concurrency/size limits.
3. User prompts — they are forwarded to Google's Gemini web service;
   treat them as sensitive and never log them (the gateway doesn't).

## Authentication

- Production (`APP_ENV=production` or `REQUIRE_API_KEY=true`) **fails to
  start** without at least one gateway key — there is no unauthenticated
  production mode to fall into by accident.
- Accepted credentials: `Authorization: Bearer <key>`, `x-api-key`,
  `x-goog-api-key`, `?key=` (Google style). Compared with
  `secrets.compare_digest`. Multiple comma-separated keys supported for
  rotation: add the new key, redeploy, verify, remove the old key.
- Generate keys with `python scripts/generate_api_key.py`
  (`secrets` module, 32 random bytes, `sk-aix-...` format). Production
  keys shorter than 16 characters are rejected at startup.
- Keys are never logged (access logs strip query strings; request logs
  redact `Bearer …`/`sk-…`/`key=…`), never returned by any route, and
  never present in client JavaScript you distribute — clients must hold
  their own key server-side (or in a user's own client config).
- `/health`, `/ready`, `/` are public but reveal no configuration,
  keys, model internals beyond the public model list, or environment.

## Secrets handling

- Put secrets only in Render environment variables (or your shell /
  a local git-ignored `.env`). `render.yaml` uses `sync: false` for
  `GATEWAY_API_KEYS` — Render prompts you at setup; the value never
  enters git.
- `.env`, `config.json`, `cookie.txt`, `gemini-auth.json`, `token`,
  logs, and databases are covered by `.gitignore` **and** `.dockerignore`.
- **Do not upload personal Google session cookies to cloud hosting**
  and never commit them. The cloud deployment runs in upstream's
  anonymous mode; the optional cookie path (for real `gemini-3.1-pro`
  routing with a paid Gemini Advanced subscription) is a local/self-hosted
  feature only. Cookies are full account credentials in practice.
- The gateway key is independent of any upstream credential; no Google
  credential is exposed through the API.

## Network / HTTP hardening

- CORS is **deny by default**; only origins listed in `ALLOWED_ORIGINS`
  receive `Access-Control-Allow-Origin` (never with credentials).
- TLS verification to `gemini.google.com` stays enabled (`verify=True`,
  default SSL context). HTTPS to clients is terminated by Render.
- Request body cap (`MAX_REQUEST_BYTES` → 413, chunked bodies included),
  per-key rate limit (→ 429 + `Retry-After`), in-flight concurrency cap
  (→ 503), upstream timeouts, and bounded retries with backoff /
  `Retry-After` respect. Threads are bounded by the concurrency gate
  for inference routes; the HTTP server uses daemon threads with a
  bounded listen queue.
- Error responses are sanitised (secret patterns redacted, length-capped);
  raw upstream exceptions are not returned verbatim.
- Responses carry `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`.

## Privacy / data handling

- The gateway stores no conversations and writes no prompt contents to
  log files (only lengths/metadata). Rate-limit state is in-memory only.
- **Upstream limitation you must disclose to your users:** prompts and
  files are sent to Google's Gemini web service, whose data handling is
  governed by Google's consumer-service terms — do not send secrets,
  personal data, or regulated content through this gateway unless you
  understand and accept that. Upstream may also retain account history
  for cookie-authenticated, non-temporary chats.
- Image URLs in requests are fetched server-side (SSRF surface): only
  HTTP(S) URLs are fetched, with timeouts — still, do not let untrusted
  users freely submit image URLs to a public instance without review.

## Abuse & platform notes

- Rate limits are per gateway key on **this** instance; Google's own
  throttling/blocking of cloud IPs may still apply and is not bypassed.
- Do not use this gateway to circumvent provider authentication, usage
  limits, subscriptions, or access controls. `gemini-3.1-pro` without a
  qualifying subscription falls back to Flash upstream — documented,
  not disguised.
- Render Free web services sleep when idle. This project deliberately
  contains **no** artificial keep-alive/self-ping traffic. For always-on
  behaviour use a paid Render instance (or equivalent) — see DEPLOYMENT.md §24.

## Reporting / rotation checklist

1. Suspect a leak → generate a new key, replace `GATEWAY_API_KEYS`,
   redeploy, revoke the old key (remove it from the list; extra keys
   after a comma remain valid until removed).
2. Check Render logs for `401` spikes (attack or a misconfigured client).
3. Rotate on personnel/client changes; keep ≤ a handful of active keys.

## Upstream terms reminder

This gateway talks to Gemini's consumer web endpoint, not an official
Gemini API. Google may change, throttle, or block this access (including
from datacenter IPs) without notice. Run `scripts/live_test.py` after
deploying and after upstream changes; a `BLOCKED` result with HTTP 502
means upstream refusal, not a gateway bug to "fix" by spoofing.
