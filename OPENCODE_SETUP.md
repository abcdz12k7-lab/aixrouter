# OpenCode Setup Guide — Aix Gemini Gateway

## 1. Configuration (`opencode.json`)

Use `examples/opencode.json` (or merge `provider.aix-gemini` into `~/.config/opencode/opencode.jsonc`):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "aix-gemini": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Aix Gemini Gateway",
      "options": {
        "baseURL": "https://aixrouter.onrender.com/v1",
        "apiKey": "{env:GATEWAY_API_KEY}"
      },
      "models": {
        "gemini-3.6-flash": { "name": "Gemini 3.6 Flash (Aix Gateway)" },
        "gemini-2.5-flash": { "name": "Gemini 2.5 Flash (Official Gemini API)" }
      }
    }
  }
}
```

## 2. Environment Variable

Set `GATEWAY_API_KEY` in your shell before running OpenCode (never hardcode the key in `opencode.json`):

```powershell
$env:GATEWAY_API_KEY = "sk-aix-YOUR_KEY"
```

## 3. Running OpenCode

```powershell
opencode run --pure --auto -m aix-gemini/gemini-3.6-flash "Inspect the project, identify the bug in app.py, fix it, and verify that add(2, 3) returns 5."
```

> **Note on non-interactive shells & large skill catalogs:** If running from a piped/non-TTY shell on Windows, close stdin (`"" | opencode run ...`). If you have hundreds of local skills installed, set `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=true` and `OPENCODE_DISABLE_EXTERNAL_SKILLS=true` for `gemini_web` so the system prompt stays within upstream limits.
