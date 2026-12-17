# Production Verification — Aix Gemini Gateway

Target: `https://aixrouter.onrender.com`  
Deployed Commit: `f32bd93`

## Verified Live Checks
- `GET /health` -> `200 {"status":"healthy"}`
- `GET /ready` -> `200 {"status":"ready","ai_ready":true,"version":"1.2.0","providers":[...]}` (`gemini_web` operational; `gemini_api`, `openai_compatible`, `ollama` unconfigured)
- `GET /v1/models` (no key) -> `401 authentication_error` with `X-Request-Id`
- `GET /v1/models` (valid key) -> `200` (9 models)
- `GET /v1/chat/completions` -> `405 method_not_allowed`
- `POST /v1/chat/completions` (`temperature: 9.9`) -> `422 invalid_request_error` (`param: "temperature"`)
- `POST /v1/chat/completions` (`model: "aix-auto"`, non-stream & stream) -> `503 service_unavailable`: `"upstream error: Gemini web upstream challenged the request (anti-bot redirect)"`

## Production AI Inference Blocker
`GEMINI_API_KEY` (and `OPENAI_COMPATIBLE_API_KEY`) is not yet configured in the Render Dashboard Environment, and `gemini.google.com` challenges Render's datacenter IP. Setting `GEMINI_API_KEY`, `DEFAULT_PROVIDER=gemini_api`, and `DEFAULT_MODEL=gemini-2.5-flash` in Render immediately enables production inference, streaming, native tool calling, and OpenCode.
