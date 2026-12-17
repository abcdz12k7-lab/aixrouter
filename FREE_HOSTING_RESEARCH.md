# Free & Low-Cost Hosting Research for Self-Hosted AI Gateway

> **Key Distinction:** Running the Python **gateway** requires only ~128–512 MB RAM (Render Free, Fly.io, etc.), whereas running **open-weight LLM inference** (Ollama / llama.cpp / vLLM) requires **8–24+ GB RAM** (CPU) or **8–24+ GB GPU VRAM**.

## Platform Comparison

| Platform | Official URL | Free Tier | Credit Card | CPU / RAM / GPU | Storage | Docker / Ollama / SSE | India / Nearby | Monthly Cost (INR) |
|---|---|---|---|---|---|---|---|---|
| **Oracle Cloud (OCI)** | https://www.oracle.com/cloud/free/ | **Yes (Always Free)** | Yes (verification) | **4 ARM OCPUs + 24 GB RAM** (Ampere A1, PAYG-upgraded free) | 200 GB | Yes / Yes (CPU) / Yes | **Mumbai, Hyderabad** | **₹0 / mo** |
| **Hetzner Cloud** | https://www.hetzner.com/cloud | No (paid) | Card / PayPal | 4 vCPU / 8 GB RAM (`CX32`/equiv) | 80–160 GB NVMe | Yes / Yes (CPU) / Yes | **Singapore** (~40ms to India) | **~₹650–₹1,100 / mo** |
| **RunPod** | https://www.runpod.io/ | No (pay-per-sec) | Yes | **RTX 3090 (24 GB VRAM)** ~$0.22/hr | Persistent vol | Yes / Yes (GPU) / Yes | Global | ~₹18/hr (~₹1,100/mo @ 2h/day; ~₹13,500/mo 24/7) |
| **Vast.ai** | https://vast.ai/ | No (marketplace) | Yes | **RTX 3090 (24 GB VRAM)** ~$0.10–0.20/hr | Host disk | Yes / Yes (GPU) / Yes | Global | ~₹9–₹17/hr |
| **Hugging Face Spaces** | https://huggingface.co/spaces | 2 vCPU / 16 GB RAM (sleeps 48h idle) | No (free CPU) | 2 vCPU / 16 GB RAM (GPU paid) | Ephemeral (free) | Yes / Limited / Yes | US/EU | ₹0 (sleeps; not 24/7 for large Ollama) |
| **Render** | https://render.com/ | 512 MB RAM (sleeps 15m) | No | 0.1 CPU / 512 MB RAM | Ephemeral | Yes / **No** (512 MB too small) / Yes | **Singapore** | ₹0 (gateway-only; cannot host 7B LLM) |
| **DigitalOcean / AWS / GCP / Azure** | digitalocean.com / aws.amazon.com / cloud.google.com / azure.microsoft.com | Trial credits only (e.g. $200–$300, 30–90 days); AWS/GCP micro free VMs have only 1 GB RAM | Yes | 1 GB RAM (free micro) | 30 GB | Gateway only on free; 16 GB+ paid | Mumbai/Singapore | ₹4,000–₹8,000+/mo for 16 GB RAM |
| **Railway / Fly.io** | railway.app / fly.io | Trial / small pay-as-you-go | Yes | 512 MB–8 GB | Paid volumes | Yes / Paid RAM / Yes | Singapore/Mumbai | ₹500–₹3,500+/mo |

## Top 3 Recommendations
- **OPTION A (Best Genuinely Free 24/7)**: **Oracle Cloud Always Free `VM.Standard.A1.Flex` (4 OCPUs, 24 GB RAM, 200 GB storage, Mumbai/Hyderabad)** — **₹0/month** (credit card needed for verification; upgrade to PAYG so you get the full 4 OCPU / 24 GB free allowance, and stay inside Always Free limits). Runs `qwen2.5-coder:7b` on CPU (~3–6 tok/s) 24/7!
- **OPTION B (Lowest-Cost Reliable Paid)**: **Hetzner Cloud Singapore (4 vCPU, 8–16 GB RAM)** — **~₹650–₹1,500/month**, fast NVMe, 20 TB EU / generous Singapore traffic, no free-tier capacity lottery.
- **OPTION C (Best Production GPU)**: **RunPod Secure/Community Cloud RTX 3090 / RTX 4090 (24 GB VRAM)** — **~₹18–₹35/hr**, runs `qwen2.5-coder:14b` or `32b` at **40–80+ tok/s** with 32K+ context for instant OpenCode agent execution.
