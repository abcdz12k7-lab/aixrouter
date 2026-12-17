param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" }),
    [string[]]$Models = @("aix-auto", "gemini-2.5-flash", "gemini-3.6-flash")
)

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY is not set." -ForegroundColor Red
    exit 2
}

$headers = @{
    "Authorization" = "Bearer $($env:GATEWAY_API_KEY)"
    "Content-Type"  = "application/json"
}

foreach ($m in $Models) {
    $body = @{
        model    = $m
        messages = @(@{ role = "user"; content = "Reply with exactly AIX_AI_WORKING" })
        stream   = $false
    } | ConvertTo-Json -Depth 4
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $resp = Invoke-RestMethod -Method Post -Uri "$BaseUrl/chat/completions" -Headers $headers -Body $body -TimeoutSec 60
        $sw.Stop()
        $text = ($resp.choices[0].message.content | Out-String).Trim()
        Write-Host "[PASS] $m ($($sw.ElapsedMilliseconds) ms): $text" -ForegroundColor Green
    } catch {
        $sw.Stop()
        Write-Host "[FAIL/BLOCKED] $m ($($sw.ElapsedMilliseconds) ms): $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
