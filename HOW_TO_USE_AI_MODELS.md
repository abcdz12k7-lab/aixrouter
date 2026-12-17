# How to Use AI Models — Aix Gemini Gateway

## 1. Set Your Gateway API Key in Windows PowerShell
Never hardcode your key in scripts. Set it in your PowerShell session:
```powershell
$env:GATEWAY_API_KEY = "sk-aix-YOUR_GATEWAY_KEY"
```

## 2. Check Gateway & Provider Status
```powershell
.\scripts\check_gateway.ps1
```

## 3. List Available Models
```powershell
.\scripts\list_models.ps1
```

## 4. Start Interactive AI Chat
```powershell
.\scripts\chat_ai.ps1
```
Inside chat, use:
- `/models` — list models
- `/use gemini-2.5-flash` — switch model
- `/clear` — reset conversation history
- `/exit` — quit

## 5. Use Automatic Model Routing (`aix-auto`)
Send `"model": "aix-auto"` in any request. The gateway automatically picks the healthiest configured provider and its default free-tier model.

## 6. Use OpenCode Coding Agent
```powershell
.\scripts\start_opencode.ps1 -Model aix-gemini/aix-auto
```
Or run a one-shot coding task:
```powershell
.\scripts\start_opencode.ps1 -Model aix-gemini/gemini-2.5-flash -Prompt "Inspect app.py, fix the bug, and run tests."
```
