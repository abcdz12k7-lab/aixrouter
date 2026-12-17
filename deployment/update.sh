#!/usr/bin/env bash
set -euo pipefail

PROFILE="${1:-cpu}"
git pull --ff-only
if [ "$PROFILE" = "gpu" ]; then
  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build --remove-orphans
else
  docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build --remove-orphans
fi
./deployment/healthcheck.sh
