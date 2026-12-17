#!/usr/bin/env bash
set -euo pipefail

echo "Checking Ollama container..."
docker compose ps ollama
echo "Installed models:"
docker exec aix-ollama ollama list
