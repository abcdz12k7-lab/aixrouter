#!/usr/bin/env bash
set -euo pipefail

MODEL="${1:-qwen2.5-coder:7b}"
echo "Pulling model '$MODEL' into aix-ollama container..."
docker exec aix-ollama ollama pull "$MODEL"
echo "Installed models:"
docker exec aix-ollama ollama list
