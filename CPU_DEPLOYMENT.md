# CPU Deployment Profile (`docker-compose.cpu.yml`)

Use this profile on CPU-only servers (e.g. Oracle Cloud Always Free 4 OCPU / 24 GB RAM or Hetzner 4 vCPU / 8–16 GB RAM).

```bash
./deployment/deploy.sh cpu
./scripts/download_model.sh qwen2.5-coder:7b
```

- Sets `OLLAMA_NUM_PARALLEL=1` and `MAX_CONCURRENT_REQUESTS=2` to prevent CPU thrashing and OOM.
- Caps `aix-gateway` at 512 MB RAM and `ollama` at 18 GB RAM (configurable via `OLLAMA_MEM_LIMIT`).
- Increases `REQUEST_TIMEOUT=240` for longer CPU prompt evaluation.
