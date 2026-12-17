# GPU Deployment Profile (`docker-compose.gpu.yml`)

Use this profile on NVIDIA GPU servers (e.g. RunPod / Vast.ai RTX 3090 or RTX 4090 with 24 GB VRAM) with `nvidia-container-toolkit` installed.

```bash
./deployment/deploy.sh gpu
./scripts/download_model.sh qwen2.5-coder:14b
```

- Reserves all NVIDIA GPUs for `aix-ollama` and enables `OLLAMA_FLASH_ATTENTION=1`.
- Sets `OLLAMA_NUM_PARALLEL=4` for fast concurrent streaming and OpenCode agent loops.
- For 24 GB VRAM, `qwen2.5-coder:32b` (Q4_K_M, ~19.8 GB) or `qwen2.5-coder:14b` (~9 GB, 32K+ context) runs at 40–80+ tok/s.
