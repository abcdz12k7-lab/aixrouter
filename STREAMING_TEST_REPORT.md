# Streaming Test Report

## 1. Automated & Mocked SSE Verification (PASS)
- Verified in `tests/test_streaming.py`, `tests/test_providers.py`, and `tests/test_audit_fixes.py`:
  - `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `X-Request-Id`.
  - Role initialization chunk (`{"role": "assistant"}`), incremental `delta.content` chunks, `delta.tool_calls` chunks, `finish_reason: "stop"` / `"tool_calls"`, and `data: [DONE]`.
  - Pre-content upstream failure returns JSON `502`/`503`/`504` (never empty `200` SSE).
  - Mid-stream failure emits in-band SSE error event without `finish_reason: "stop"` or `[DONE]`.

## 2. Live Local & Production Streaming
- **Local `gemini_web` streaming**: **PASS** (`STREAM_HAS_DONE: True`, `HAS_MARKER: True`).
- **Live Render production streaming**: **BLOCKED** (`503 service_unavailable` anti-bot redirect on `gemini_web`; no remote Ollama server deployed yet).
- **Live self-hosted Ollama streaming**: **NOT RUN** (Ollama not installed locally; `C:\` has 3.1 GB free disk space; deploy `docker-compose.yml` to Oracle Cloud / Hetzner / RunPod and run `scripts/test_streaming.ps1`).
