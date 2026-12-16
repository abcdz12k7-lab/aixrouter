# Aix Gemini Gateway -- Windows PowerShell examples
# Env:
#   $env:GATEWAY_BASE_URL = "https://<service>.onrender.com/v1"
#   $env:GATEWAY_API_KEY  = "sk-aix-..."
#   $env:GATEWAY_MODEL    = "gemini-3.5-flash-thinking"   (optional)
$ErrorActionPreference = "Stop"

if (-not $env:GATEWAY_BASE_URL) { throw "Set GATEWAY_BASE_URL" }
if (-not $env:GATEWAY_API_KEY)  { throw "Set GATEWAY_API_KEY" }
$Model = if ($env:GATEWAY_MODEL) { $env:GATEWAY_MODEL } else { "gemini-3.5-flash-thinking" }
$Root  = $env:GATEWAY_BASE_URL -replace '/v1$', ''
$Headers = @{ Authorization = "Bearer $env:GATEWAY_API_KEY" }

Write-Host "== health =="
Invoke-RestMethod -Uri "$Root/health" -Method Get | ConvertTo-Json

Write-Host "== models =="
Invoke-RestMethod -Uri "$env:GATEWAY_BASE_URL/models" -Headers $Headers -Method Get |
    ConvertTo-Json -Depth 4

Write-Host "== chat (non-streaming) =="
$Body = @{
    model    = $Model
    messages = @(@{ role = "user"; content = "Hello!" })
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri "$env:GATEWAY_BASE_URL/chat/completions" `
    -Headers $Headers -ContentType "application/json" -Method Post -Body $Body |
    ConvertTo-Json -Depth 6

Write-Host "== chat via curl.exe (streaming) =="
# PowerShell mangles JSON quoting for native exes; curl.exe + --% keeps it literal.
$Json = '{"model":"' + $Model + '","stream":true,"messages":[{"role":"user","content":"Hello!"}]}'
curl.exe --% -sN %GATEWAY_BASE_URL%/chat/completions -H "Content-Type: application/json" -H "Authorization: Bearer %GATEWAY_API_KEY%" -d "{\"model\":\"gemini-3.5-flash-thinking\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"Hello!\"}]}"
