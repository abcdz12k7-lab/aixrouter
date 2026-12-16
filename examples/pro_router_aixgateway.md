# ProRouter + AixGateway integration example

Both clients speak the standard OpenAI-compatible protocol, so pointing them at the Aix Gemini Gateway only requires a base URL, an API key, and a model name.

## Requirements

- Deployed gateway URL (Render, live): `https://aixrouter.onrender.com`
- A production API key: `sk-aix-...` (see `C:\Users\Lenovo\New folder (18)\aix-gemini-gateway-credentials.txt`)
- The key must be set as `GATEWAY_API_KEYS` in the Render environment

## 1. ProRouter (OpenAI-compatible backend)

In ProRouter, add a custom/OpenAI-compatible provider:

| Field | Value |
|---|---|
| Base URL | `https://aixrouter.onrender.com/v1` |
| API Key | your `sk-aix-...` key |
| Model | `gemini-3.6-flash` (default) or any model in the list below |

Equivalent JSON config shape:

```json
{
  "providers": {
    "aix-gemini": {
      "base_url": "https://aixrouter.onrender.com/v1",
      "api_key": "sk-aix-...DO-NOT-COMMIT",
      "models": [
        "gemini-3.6-flash",
        "gemini-3.7-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-thinking",
        "gemini-3.5-flash-thinking-lite",
        "gemini-3.1-pro",
        "gemini-3.1-pro-enhanced",
        "gemini-auto",
        "gemini-flash-lite"
      ]
    }
  }
}
```

Notes:
- `gemini-3.1-pro` and `gemini-3.1-pro-enhanced` require a configured Google cookie; anonymous fallback is Flash.
- Model names are case-sensitive; unknown models return HTTP 404.

## 2. AixGateway (OpenAI-compatible client)

```json
{
  "base_url": "https://aixrouter.onrender.com/v1",
  "api_key": "sk-aix-...DO-NOT-COMMIT",
  "model": "gemini-3.6-flash"
}
```

Or via environment variable (recommended, keeps the key out of files):

```powershell
$env:GATEWAY_API_KEY = "<paste key from credentials file>"
$env:GATEWAY_BASE_URL = "https://aixrouter.onrender.com/v1"
```

## 3. Sanity check before wiring the client

```powershell
curl.exe -s https://aixrouter.onrender.com/health
curl.exe -s -H "Authorization: Bearer $env:GATEWAY_API_KEY" https://aixrouter.onrender.com/v1/models
```

Expected: JSON health payload, then a `data` array listing all 9 models.

## 4. Supported endpoints

- `POST /v1/chat/completions` (non-stream + `stream: true` SSE)
- `POST /v1/responses` (Codex CLI style)
- `GET /v1/models`
- `GET /health`, `GET /ready` (public, no auth)

## 5. Known caveats

- Render free plan sleeps after ~15 min of inactivity: the first request after idle can take 30–60 s (cold start).
- Upstream non-stream calls may take 30–180 s; clients should allow request timeouts of at least 300 s.
- Occasional upstream refusals surface as a normal text reply with `finish_reason: "stop"` instead of a tool call; retry the request if tools are required.
- Tool calling is prompt-emulated (single-turn function/tool block), not a native Google API feature; it is verified working on the OpenAI path.
- **Live Render limitation (2026-12-16):** Google currently blocks/throttles Render's datacenter IP (HTTP 429 or a 302 redirect to google.com/sorry). The gateway correctly returns HTTP 502 upstream_error; real inference works when the same gateway runs on a residential IP (local machine). See `PRODUCTION_CONNECTION_DETAILS.md`.
- Streaming failure contract: upstream failure before the first token returns a JSON 502/504 (not an empty 200 SSE); a mid-stream failure emits a final SSE error event and closes without `[DONE]`.
