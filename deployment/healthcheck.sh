#!/usr/bin/env bash
set -euo pipefail

URL="${1:-http://127.0.0.1/health}"
READY_URL="${URL%/health}/ready"

curl -fsS --max-time 10 "$URL"
echo ""
curl -fsS --max-time 10 "$READY_URL"
echo ""
