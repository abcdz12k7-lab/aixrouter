param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" }),
    [string]$Model = $(if ($env:GATEWAY_MODEL) { $env:GATEWAY_MODEL } else { "aix-auto" })
)

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY is not set." -ForegroundColor Red
    exit 2
}

$headers = @{
    "Authorization" = "Bearer $($env:GATEWAY_API_KEY)"
    "Content-Type"  = "application/json"
}

$payload = @{
    model       = $Model
    messages    = @(@{ role = "user"; content = "What is the current weather in Chennai?" })
    tools       = @(
        @{
            type     = "function"
            function = @{
                name        = "get_weather"
                description = "Get current weather for a city"
                parameters  = @{
                    type       = "object"
                    properties = @{ city = @{ type = "string" } }
                    required   = @("city")
                }
            }
        }
    )
    tool_choice = "required"
} | ConvertTo-Json -Depth 8

try {
    $resp = Invoke-RestMethod -Method Post -Uri "$BaseUrl/chat/completions" -Headers $headers -Body $payload -TimeoutSec 60
    $resp | ConvertTo-Json -Depth 8
} catch {
    Write-Host "Tool test failed/blocked: $($_.Exception.Message)" -ForegroundColor Yellow
    if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
    exit 1
}
