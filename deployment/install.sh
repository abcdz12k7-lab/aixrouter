#!/usr/bin/env bash
set -euo pipefail

echo "Installing Docker Engine & Compose plugin..."
if command -v docker >/dev/null 2>&1; then
  echo "Docker already installed: $(docker --version)"
else
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER" || true
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example — edit .env and set GATEWAY_API_KEYS and AIX_DOMAIN."
fi
echo "Install complete."
