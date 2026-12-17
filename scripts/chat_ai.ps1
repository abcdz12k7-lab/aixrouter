param(
    [string]$BaseUrl = $(if ($env:GATEWAY_BASE_URL) { $env:GATEWAY_BASE_URL.TrimEnd('/') } else { "https://aixrouter.onrender.com/v1" }),
    [string]$Model = $(if ($env:GATEWAY_MODEL) { $env:GATEWAY_MODEL } else { "aix-auto" })
)

if (-not $env:GATEWAY_API_KEY) {
    Write-Host "ERROR: GATEWAY_API_KEY is not set. Run: `$env:GATEWAY_API_KEY = 'sk-aix-...'" -ForegroundColor Red
    exit 2
}

$headers = @{
    "Authorization" = "Bearer $($env:GATEWAY_API_KEY)"
    "Content-Type"  = "application/json"
}

function Get-AvailableModels {
    try {
        $m = Invoke-RestMethod -Uri "$BaseUrl/models" -Headers @{ "Authorization" = "Bearer $($env:GATEWAY_API_KEY)" } -TimeoutSec 20
        return @("aix-auto") + ($m.data | ForEach-Object { $_.id })
    } catch {
        return @("aix-auto", "gemini-2.5-flash", "gemini-3.6-flash")
    }
}

$history = [System.Collections.Generic.List[hashtable]]::new()
Write-Host "Aix Gemini Gateway Interactive Chat ($BaseUrl)" -ForegroundColor Cyan
Write-Host "Current model: $Model" -ForegroundColor Green
Write-Host "Commands: /models | /use <model> | /clear | /exit" -ForegroundColor DarkGray

while ($true) {
    $inputText = Read-Host "`nYou"
    if ($null -eq $inputText) { break }
    $trimmed = $inputText.Trim()
    if (-not $trimmed) { continue }
    if ($trimmed -eq "/exit" -or $trimmed -eq "/quit") { break }
    if ($trimmed -eq "/clear") {
        $history.Clear()
        Write-Host "Conversation history cleared." -ForegroundColor Yellow
        continue
    }
    if ($trimmed -eq "/models") {
        $avail = Get-AvailableModels
        Write-Host "Available models:" -ForegroundColor Cyan
        $avail | ForEach-Object { Write-Host "  - $_" }
        continue
    }
    if ($trimmed -like "/use *") {
        $newModel = $trimmed.Substring(5).Trim()
        if ($newModel) {
            $Model = $newModel
            Write-Host "Switched model to: $Model" -ForegroundColor Green
        }
        continue
    }

    $history.Add(@{ role = "user"; content = $trimmed })
    $payload = @{
        model    = $Model
        messages = $history
        stream   = $false
    } | ConvertTo-Json -Depth 6

    try {
        $resp = Invoke-RestMethod -Method Post -Uri "$BaseUrl/chat/completions" -Headers $headers -Body $payload -TimeoutSec 120
        $reply = $resp.choices[0].message.content
        $history.Add(@{ role = "assistant"; content = $reply })
        Write-Host "`nAI ($Model):" -ForegroundColor Cyan
        Write-Host $reply
    } catch {
        $history.RemoveAt($history.Count - 1)
        Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    }
}
