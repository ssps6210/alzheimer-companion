# 啟動、停止、看門狗共用的函式。用法：. "$PSScriptRoot\common.ps1"
# 兩個服務都用專案 venv 的 python 跑在 Windows 上：
#   companion_web.py  :8080   網頁、語音辨識、護欄、記憶、通知
#   voice_server.py   :50000  家人的聲音（有顯卡用 Qwen3-TTS，沒有用 XTTS）
$Root = Split-Path -Parent $PSScriptRoot
$Py   = Join-Path $Root 'venv\Scripts\python.exe'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

function Find-Py($script) {
    # 用命令列找，不只看 port：companion 載入 Whisper 的 30-60 秒內還沒開 :8080，
    # 只看 port 會誤判沒在跑，再起第二支就會搶 VRAM 撞掛。
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*$script*" }
}

function Stop-Py($script) {
    Find-Py $script | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Start-Py($script, $log) {
    if (Find-Py $script) { return $false }
    Start-Process -FilePath $Py -ArgumentList $script -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput "$Root\$log.out.log" -RedirectStandardError "$Root\$log.err.log"
    return $true
}

function Start-Companion { Start-Py 'companion_web.py' 'server' }
function Start-Voice     { Start-Py 'voice_server.py'  'voice' }

function Get-Health($port, $path = 'health', $timeout = 20) {
    # companion 的 /health 會真的問一次大腦，要好幾秒；等太短會把正常的服務當成當掉
    try { return Invoke-RestMethod "http://localhost:$port/$path" -TimeoutSec $timeout } catch { return $null }
}

function Wait-Until($seconds, [scriptblock]$ok) {
    for ($i = 0; $i -lt $seconds; $i += 2) {
        if (& $ok) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Get-EnvValue($name) {
    $envFile = Join-Path $Root '.env'
    if (-not (Test-Path $envFile)) { return $null }
    foreach ($line in Get-Content $envFile -Encoding UTF8) {
        $t = $line.Trim()
        if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) {
            $k, $v = $t.Split('=', 2)
            if ($k.Trim() -eq $name) { return $v.Trim() }
        }
    }
    return $null
}

# 由腳本自己發通知：companion 掛掉時不能靠它轉發。Telegram、LINE 有設哪個就發哪個。
function Notify-Family($text) {
    $sent = @()
    $token = Get-EnvValue 'TELEGRAM_BOT_TOKEN'; $chat = Get-EnvValue 'TELEGRAM_CHAT_ID'
    if ($token -and $chat) {
        try {
            Invoke-RestMethod -Method Post -Uri "https://api.telegram.org/bot$token/sendMessage" `
                -Body @{ chat_id = $chat; text = $text } -TimeoutSec 10 | Out-Null
            $sent += 'Telegram'
        } catch {}
    }
    $line = Get-EnvValue 'LINE_CHANNEL_ACCESS_TOKEN'; $to = Get-EnvValue 'LINE_TO'
    if ($line -and $to) {
        try {
            $body = @{ to = $to; messages = @(@{ type = 'text'; text = $text }) } | ConvertTo-Json -Depth 4
            Invoke-RestMethod -Method Post -Uri 'https://api.line.me/v2/bot/message/push' `
                -Headers @{ Authorization = "Bearer $line" } -ContentType 'application/json; charset=utf-8' `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 10 | Out-Null
            $sent += 'LINE'
        } catch {}
    }
    return $sent
}
