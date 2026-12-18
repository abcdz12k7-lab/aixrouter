param(
    [int]$Port = 8081,
    [string]$BindHost = "127.0.0.1",
    [string]$CookieFile = "",
    [switch]$NoAuth
)

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if ($NoAuth) {
    if ($BindHost -notin @("127.0.0.1", "localhost", "::1")) {
        Write-Host "ERROR: -NoAuth is only permitted when BindHost is localhost/127.0.0.1." -ForegroundColor Red
        exit 2
    }
    $env:APP_ENV = "development"
    $env:REQUIRE_API_KEY = "false"
    $env:GATEWAY_API_KEYS = ""
    Write-Host "Starting local gateway in keyless dev mode (bound strictly to $BindHost)." -ForegroundColor Yellow
} else {
    if (-not $env:GATEWAY_API_KEY) {
        $sec = Read-Host "Enter Gateway API Key (or press Enter to auto-generate one for this session)" -AsSecureString
        $plain = [System.Net.NetworkCredential]::new("", $sec).Password
        if ($plain) {
            $env:GATEWAY_API_KEY = $plain
        } else {
            $env:GATEWAY_API_KEY = (& "$RepoRoot\.venv\Scripts\python.exe" "$RepoRoot\scripts\generate_api_key.py" | Select-String -Pattern "^sk-aix-" | Select-Object -First 1).ToString().Trim()
            Write-Host "Generated session GATEWAY_API_KEY (stored in `$env:GATEWAY_API_KEY only)." -ForegroundColor Yellow
        }
    }
    $env:APP_ENV = "production"
    $env:REQUIRE_API_KEY = "true"
    $env:GATEWAY_API_KEYS = $env:GATEWAY_API_KEY
}

$env:GATEWAY_BASE_URL = "http://127.0.0.1:$Port/v1"
$env:HOST = $BindHost
$env:PORT = "$Port"

$py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "Starting local Aix Gemini Gateway at http://${BindHost}:${Port}/v1 ..." -ForegroundColor Cyan
if ($CookieFile) {
    & $py -u "$RepoRoot\gemini_web2api.py" --host $BindHost --port $Port --cookie-file $CookieFile
} else {
    & $py -u "$RepoRoot\gemini_web2api.py" --host $BindHost --port $Port
}
