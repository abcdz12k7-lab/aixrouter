#!/usr/bin/env bash
set -euo pipefail

PROFILE="${1:-cpu}"
if [ "$PROFILE" = "gpu" ]; then
  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
else
  docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build
fi
docker compose ps
