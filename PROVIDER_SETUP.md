# Provider Setup Guide (Free-Tier Official APIs + Render)

Your gateway supports four providers:
1. `gemini_api` — **Official Google Gemini API** (recommended for Render production)
2. `openai_compatible` — **OpenRouter / Groq / any OpenAI-compatible API** (great free-tier fallback)
3. `ollama` — **Local Ollama** (self-hosted hardware)
4. `gemini_web` — **Anonymous Gemini Web2API** (works from residential IPs; challenged by Google from Render datacenter IPs)

---

## Option 1: Official Google Gemini API (`gemini_api`) — Recommended

1. **Official URL**: https://aistudio.google.com/apikey
2. **Account & Key Generation**:
   - Sign in with your Google account.
   - Click **Create API key** -> select or create a Google Cloud project -> copy the generated key.
   - **Billing / Credit Card**: Not required for the Google AI Studio free tier.
   - **Free Tier Quotas**: Subject to published per-minute (RPM) and per-day (RPD) limits on Google AI Studio (see https://ai.google.dev/gemini-api/docs/rate-limits). Prompts on the free tier may be used by Google to improve products per Google's terms.
3. **Render Environment Variables** (Render Dashboard -> `aixrouter` -> **Environment**):

| Variable | Value | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | `<your-google-ai-studio-key>` | Enables `gemini_api` provider |
| `DEFAULT_PROVIDER` | `gemini_api` | Routes default requests to official API |
| `DEFAULT_MODEL` | `gemini-2.5-flash` | Verified tool-capable default model |
| `ENABLE_PROVIDER_FALLBACK` | `true` | Allows fallback between configured providers |
| `PROVIDER_PRIORITY` | `gemini_api,openai_compatible,gemini_web,ollama` | Order of providers |

*(Keep your existing `GATEWAY_API_KEYS` / `GATEWAY_API_KEY` unchanged! Never confuse your gateway key with `GEMINI_API_KEY`.)*

---

## Option 2: Free-Tier Fallback via Groq or OpenRouter (`openai_compatible`)

### Groq (Fast Free Tier)
- **Official Key URL**: https://console.groq.com/keys
- **Billing**: No credit card required for free tier; rate-limited by RPM/TPM/RPD.
- **Render Variables**:
  - `OPENAI_COMPATIBLE_BASE_URL` = `https://api.groq.com/openai/v1`
  - `OPENAI_COMPATIBLE_API_KEY` = `<your-groq-key>`
  - `OPENAI_COMPATIBLE_MODELS` = `llama-3.3-70b-versatile,llama-3.1-8b-instant`

### OpenRouter (Free `:free` Models)
- **Official Key URL**: https://openrouter.ai/keys
- **Billing**: No credit card required for `:free` models (rate-limited; e.g. 20 RPM / 50-200 RPD depending on account).
- **Render Variables**:
  - `OPENAI_COMPATIBLE_BASE_URL` = `https://openrouter.ai/api/v1`
  - `OPENAI_COMPATIBLE_API_KEY` = `<your-openrouter-key>`
  - `OPENAI_COMPATIBLE_MODELS` = `meta-llama/llama-3.3-70b-instruct:free`
