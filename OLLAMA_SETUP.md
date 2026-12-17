# Ollama Setup Guide (Private & Authenticated)

## 1. Mode A — Gateway + Ollama on the Same Server (Recommended)
1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   python3 scripts/generate_api_key.py   # paste into GATEWAY_API_KEYS in .env
   ```
2. Set in `.env`:
   ```env
   DEFAULT_PROVIDER=ollama
   PROVIDER_PRIORITY=ollama
   ENABLE_PROVIDER_FALLBACK=false
   DEFAULT_MODEL=qwen2.5-coder:7b
   OLLAMA_BASE_URL=http://ollama:11434
   OLLAMA_NUM_CTX=32768
   AIX_AGENT_MODEL=qwen2.5-coder:7b
   AIX_CODE_MODEL=qwen2.5-coder:7b
   AIX_DOMAIN=api.aixphonic.com
   ```
3. Start the stack:
   ```bash
   ./deployment/deploy.sh cpu   # or: ./deployment/deploy.sh gpu
   ```
4. Pull your models into the private `aix-ollama` container:
   ```bash
   ./scripts/download_model.sh qwen2.5-coder:7b
   ./scripts/download_model.sh qwen2.5:3b
   ```

## 2. Mode B — Gateway on Render + Private Ollama Behind Authenticated HTTPS
1. On your GPU/CPU inference server, put Ollama behind Caddy/Nginx requiring `Authorization: Bearer <OLLAMA_API_KEY>`. Never expose port `11434` unauthenticated!
2. On Render (`https://aixrouter.onrender.com`), set:
   - `DEFAULT_PROVIDER=ollama`
   - `OLLAMA_BASE_URL=https://ollama.yourdomain.com`
   - `OLLAMA_API_KEY=<same secret bearer token>`
   - `DEFAULT_MODEL=qwen2.5-coder:7b`
