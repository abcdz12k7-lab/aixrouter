#!/usr/bin/env bash
set -euo pipefail

OUT_DIR="${1:-./backups}"
mkdir -p "$OUT_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"
cp .env "$OUT_DIR/env-$STAMP.bak"
chmod 600 "$OUT_DIR/env-$STAMP.bak"
docker run --rm -v aix-gemini-gateway_caddy_data:/data -v "$(pwd)/$OUT_DIR:/backup" alpine \
  tar czf "/backup/caddy-data-$STAMP.tar.gz" -C /data .
echo "Backup saved to $OUT_DIR (timestamp $STAMP)."
