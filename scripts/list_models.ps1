param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" })
)

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY is not set. Run: `$env:GATEWAY_API_KEY = 'sk-aix-...'" -ForegroundColor Red
    exit 2
}

$headers = @{ "Authorization" = "Bearer $($env:GATEWAY_API_KEY)" }
$resp = Invoke-RestMethod -Uri "$BaseUrl/models" -Headers $headers -TimeoutSec 30
$resp.data | Select-Object id, owned_by, description | Format-Table -AutoSize
