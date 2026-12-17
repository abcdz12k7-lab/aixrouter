# Open-Weight Model Comparison (Self-Hosted Ollama)

> **Memory Rule of Thumb:** Total RAM/VRAM = `Model Weight Size (Q4_K_M)` + `KV Cache (~1–4 GB for 16K–32K context)` + `OS/Runtime (~1–2 GB)`.

| Model ID (Ollama) | Params | Quant | Download | Min RAM / VRAM | Context | Native Tools | Coding | Tamil | License |
|---|---|---|---|---|---|---|---|---|---|
| `qwen2.5-coder:1.5b` | 1.5B | Q4_K_M | ~1.0 GB | 4 GB RAM | 32K | Basic | Good (lightweight) | Basic | Apache 2.0 |
| `qwen2.5:3b` | 3B | Q4_K_M | ~1.9 GB | 6 GB RAM | 32K | Yes | Good | Fair | Qwen Research / Apache-derived |
| `qwen2.5-coder:7b` | 7B | Q4_K_M | ~4.7 GB | **10–12 GB RAM** or **8 GB VRAM** | 32K (128K max) | **Yes (strong)** | **Very Strong** | Good | Apache 2.0 |
| `qwen2.5:7b` | 7B | Q4_K_M | ~4.7 GB | **10–12 GB RAM** or **8 GB VRAM** | 32K | **Yes** | Strong | **Good** | Apache 2.0 |
| `deepseek-r1:7b` | 7B | Q4_K_M | ~4.7 GB | 10–12 GB RAM or 8 GB VRAM | 32K | Limited | Strong reasoning | Fair | MIT |
| `qwen2.5-coder:14b` | 14B | Q4_K_M | ~9.0 GB | **16–20 GB RAM** or **16 GB VRAM** | 32K | **Yes (excellent)** | **Excellent (OpenCode)** | Good | Apache 2.0 |
| `qwen2.5-coder:32b` | 32B | Q4_K_M | ~19.8 GB | **32 GB RAM** or **24 GB VRAM** | 32K–64K | **Yes (best)** | **Top-tier** | Strong | Apache 2.0 |
| `llama3.1:8b` | 8B | Q4_K_M | ~4.9 GB | 12 GB RAM or 8 GB VRAM | 32K | Yes | Good | Fair | Llama 3.1 Community |
| `gemma3:4b` | 4B | Q4_K_M | ~3.3 GB | 8 GB RAM | 32K | Limited | Fair | Good | Gemma Terms |

## Hardware Recommendations
- **4 GB RAM**: `qwen2.5-coder:1.5b` (testing only, 8K context)
- **8 GB RAM**: `qwen2.5:3b` or `qwen2.5-coder:3b`
- **16 GB RAM** (e.g. your Windows laptop): `qwen2.5-coder:7b` (16K context) for lightweight local testing
- **24 GB RAM** (e.g. Oracle Cloud Always Free A1): `qwen2.5-coder:7b` (32K context) or `qwen2.5-coder:14b` (16K context)
- **32–64 GB RAM**: `qwen2.5-coder:14b` or `qwen2.5-coder:32b`
- **8 GB GPU VRAM**: `qwen2.5-coder:7b`
- **16 GB GPU VRAM**: `qwen2.5-coder:14b`
- **24 GB GPU VRAM** (RTX 3090/4090): `qwen2.5-coder:32b`
