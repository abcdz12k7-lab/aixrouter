# Windows Quick Start — Aix Gemini Gateway

## 1. Set Your Gateway API Key
```powershell
$env:GATEWAY_API_KEY = "sk-aix-YOUR_GATEWAY_KEY"
```
To persist it across PowerShell sessions:
```powershell
[Environment]::SetEnvironmentVariable("GATEWAY_API_KEY", "sk-aix-YOUR_GATEWAY_KEY", "User")
```

## 2. Run Gateway Checks & Tests
```powershell
cd "C:\Users\Lenovo\New folder (18)\aix-gemini-gateway"
.\scripts\check_gateway.ps1
.\scripts\list_models.ps1
.\scripts\test_models.ps1
.\scripts\test_streaming.ps1
.\scripts\test_tools.ps1
```

## 3. Start Interactive Chat
```powershell
.\scripts\chat_ai.ps1
```

## 4. Start OpenCode
```powershell
.\scripts\start_opencode.ps1 -Model aix-gemini/aix-auto
```
