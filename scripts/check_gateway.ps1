param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" })
)

$RootUrl = $BaseUrl -replace '/v1$', ''
Write-Host "Checking Aix Gemini Gateway at $RootUrl ..." -ForegroundColor Cyan

try {
    $health = Invoke-RestMethod -Uri "$RootUrl/health" -TimeoutSec 30
    Write-Host "Health: $($health.status)" -ForegroundColor Green
} catch {
    Write-Host "Health check failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

try {
    $ready = Invoke-RestMethod -Uri "$RootUrl/ready" -TimeoutSec 30
    Write-Host "Ready:  $($ready.status) (ai_ready=$($ready.ai_ready), version=$($ready.version), uptime=$($ready.uptime_sec)s)" -ForegroundColor Cyan
    $ready.providers | Format-Table name, configured, authenticated, available, status, circuit, failures -AutoSize
} catch {
    Write-Host "Ready check failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
