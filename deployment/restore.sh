#!/usr/bin/env bash
set -euo pipefail

BACKUP_TAR="${1:?usage: ./deployment/restore.sh <caddy-data-*.tar.gz>}"
docker run --rm -v aix-gemini-gateway_caddy_data:/data -v "$(cd "$(dirname "$BACKUP_TAR")" && pwd):/backup" alpine \
  sh -c "rm -rf /data/* && tar xzf /backup/$(basename "$BACKUP_TAR") -C /data"
echo "Restored Caddy data from $BACKUP_TAR."
