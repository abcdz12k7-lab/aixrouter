param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" }),
    [string]$Model = $(if ($env:GATEWAY_MODEL) { $env:GATEWAY_MODEL } else { "aix-auto" })
)

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY is not set." -ForegroundColor Red
    exit 2
}

$payload = @{
    model    = $Model
    messages = @(@{ role = "user"; content = "Count from 1 to 5 separated by spaces." })
    stream   = $true
} | ConvertTo-Json -Depth 4

Write-Host "Streaming from $BaseUrl/chat/completions (model=$Model)..." -ForegroundColor Cyan
curl.exe -sS -N `
    -H "Authorization: Bearer $($env:GATEWAY_API_KEY)" `
    -H "Content-Type: application/json" `
    -d $payload `
    "$BaseUrl/chat/completions"
Write-Host ""
