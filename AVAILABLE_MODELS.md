# Available AI Models

## 1. Automatic Alias
- **`aix-auto`**: Selects the healthiest configured provider in `PROVIDER_PRIORITY` order and routes to its verified default model.

## 2. Official Gemini API Models (`gemini_api` — requires `GEMINI_API_KEY` on Render)
When `GEMINI_API_KEY` is configured, `/v1/models` dynamically discovers all models supporting `generateContent` along with `context_window` (`inputTokenLimit`), `max_output_tokens` (`outputTokenLimit`), and `capabilities` (`streaming: true`, `tool_calling: true`, `vision: true`).

| Model ID | Provider | Best For | Streaming | Native Tool Calling | Status |
|---|---|---|---|---|---|
| `gemini-2.5-flash` | `gemini_api` | General, OpenCode, coding, Tamil, vision | Yes | Yes (native) | Ready once `GEMINI_API_KEY` is set |
| `gemini-2.5-flash-lite` | `gemini_api` | Fast/low-latency tasks | Yes | Yes (native) | Ready once `GEMINI_API_KEY` is set |
| `gemini-2.5-pro` | `gemini_api` | Complex debugging & architecture | Yes | Yes (native) | Ready once `GEMINI_API_KEY` is set |

## 3. Gemini Web Models (`gemini_web` — local residential IP only; challenged on Render)
| Model ID | Description | Local Verified | Render Status |
|---|---|---|---|
| `gemini-3.6-flash` | All-around Flash model | Yes (chat, streaming, Tamil, Python, React, OpenCode) | Challenged (503 anti-bot) |
| `gemini-3.7-flash` | Latest Flash model | Listed | Challenged (503 anti-bot) |
| `gemini-3.5-flash` | Alias for `gemini-3.6-flash` | Yes | Challenged (503 anti-bot) |
| `gemini-3.5-flash-thinking` | Deep thinking (~20k chars) | Listed | Challenged (503 anti-bot) |
| `gemini-3.5-flash-thinking-lite` | Dynamic thinking | Listed | Challenged (503 anti-bot) |
| `gemini-3.1-pro` | Pro (requires cookie) | Falls back to Flash without cookie | Challenged (503 anti-bot) |
| `gemini-3.1-pro-enhanced` | Pro enhanced (requires cookie) | Falls back to Flash without cookie | Challenged (503 anti-bot) |
| `gemini-auto` | Gemini Web auto selection | Listed | Challenged (503 anti-bot) |
| `gemini-flash-lite` | Lightweight fast model | Listed | Challenged (503 anti-bot) |

## Recommendations by Use Case (once `GEMINI_API_KEY` is set)
- **General / Tamil / English conversation**: `gemini-2.5-flash` (or `aix-auto`)
- **Programming / Python / React / Node.js / Flutter**: `gemini-2.5-flash`
- **OpenCode coding agent / Debugging / Long-context**: `gemini-2.5-flash` (or `gemini-2.5-pro` for complex reasoning)
