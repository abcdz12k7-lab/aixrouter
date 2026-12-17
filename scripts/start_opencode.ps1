param(
    [string]$Model = "aix-gemini/aix-auto",
    [string]$Prompt = "",
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" })
)

$opencodeCmd = Get-Command opencode -ErrorAction SilentlyContinue
if (-not $opencodeCmd) {
    Write-Host "ERROR: 'opencode' executable not found in PATH." -ForegroundColor Red
    Write-Host "Install OpenCode or add %APPDATA%\npm to your PATH." -ForegroundColor Yellow
    exit 1
}
Write-Host "OpenCode found: $($opencodeCmd.Source) (v$(opencode --version))" -ForegroundColor Green

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY environment variable is not set." -ForegroundColor Red
    Write-Host "Set it first: `$env:GATEWAY_API_KEY = 'sk-aix-...'" -ForegroundColor Yellow
    exit 2
}

$RootUrl = $BaseUrl -replace '/v1$', ''
try {
    $ready = Invoke-RestMethod -Uri "$RootUrl/ready" -TimeoutSec 30
    Write-Host "Gateway status: $($ready.status) (ai_ready=$($ready.ai_ready))" -ForegroundColor Cyan
} catch {
    Write-Host "WARNING: Could not reach $RootUrl/ready ($($_.Exception.Message))" -ForegroundColor Yellow
}

try {
    $models = Invoke-RestMethod -Uri "$BaseUrl/models" -Headers @{ "Authorization" = "Bearer $($env:GATEWAY_API_KEY)" } -TimeoutSec 20
    Write-Host "Gateway auth OK ($($models.data.Count) models listed)." -ForegroundColor Green
} catch {
    Write-Host "ERROR: Gateway model check failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 3
}

if ($Prompt) {
    opencode run -m $Model $Prompt
} else {
    opencode -m $Model
}
