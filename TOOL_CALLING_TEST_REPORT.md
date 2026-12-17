# Tool Calling Test Report

## 1. Automated & Mocked Native Tool Calling (PASS)
- Verified in `tests/test_audit_fixes.py` and `tests/test_self_hosted_ollama.py`:
  - `OpenAICompatibleProvider` (used by Ollama, vLLM, llama.cpp, Groq, OpenRouter) forwards `tools`, `tool_choice`, `parallel_tool_calls`, and `messages`, returning `ProviderResult(tool_calls=..., finish_reason="tool_calls")` and streaming `delta.tool_calls`.
  - `GeminiApiProvider` converts OpenAI tools to `functionDeclarations` (stripping `$schema`, `additionalProperties`, `default`, `title`) and `toolConfig`.
  - `tool_choice="required"` returns HTTP `422` (`param: "tool_choice"`) if a non-native provider (`gemini_web`) responds with plain text instead of a tool call.

## 2. Live Tool Calling & OpenCode Agent Tests
- **Local OpenCode (`app.py` bug fix via `gemini_web`)**: **PASS** (read `app.py`, edited `return a - b` -> `return a + b`, ran `python -c "from app import add; assert add(2, 3) == 5"` -> `5` in 40s).
- **Standalone `gemini_web` `tool_choice=required`**: **FAIL** (upstream web model answered in plain text; gateway correctly rejected with `422`).
- **Live self-hosted Ollama tool calling (`qwen2.5-coder:7b` / `14b`)**: **NOT RUN** (awaiting remote server deployment; `C:\` has 3.1 GB free).
