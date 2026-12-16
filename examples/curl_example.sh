#!/usr/bin/env bash
# Aix Gemini Gateway -- curl examples (bash / macOS / Linux)
# Env: GATEWAY_BASE_URL=https://<service>.onrender.com/v1
#      GATEWAY_API_KEY=sk-aix-...
set -euo pipefail

: "${GATEWAY_BASE_URL:?set GATEWAY_BASE_URL}"
: "${GATEWAY_API_KEY:?set GATEWAY_API_KEY}"
MODEL="${GATEWAY_MODEL:-gemini-3.5-flash-thinking}"

echo "== health =="
curl -s "${GATEWAY_BASE_URL%/v1}/health"
echo

echo "== models =="
curl -s "${GATEWAY_BASE_URL}/models" \
  -H "Authorization: Bearer ${GATEWAY_API_KEY}"
echo

echo "== chat (non-streaming) =="
curl -s "${GATEWAY_BASE_URL}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${GATEWAY_API_KEY}" \
  -d "{\"model\":\"${MODEL}\",\"messages\":[{\"role\":\"user\",\"content\":\"Hello!\"}]}"
echo

echo "== chat (streaming SSE) =="
curl -sN "${GATEWAY_BASE_URL}/chat/completions" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${GATEWAY_API_KEY}" \
  -d "{\"model\":\"${MODEL}\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"Hello!\"}]}"
