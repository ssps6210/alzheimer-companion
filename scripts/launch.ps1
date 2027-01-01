# 一鍵啟動：companion → 等語音辨識載好 → 家人的聲音 → 看門狗 → 打開兩個分頁
$ErrorActionPreference = 'SilentlyContinue'
. "$PSScriptRoot\common.ps1"
try { $Host.UI.RawUI.WindowTitle = '爺爺陪伴系統 · 啟動' } catch {}

Write-Host ''
Write-Host '=====================================' -ForegroundColor Cyan
Write-Host '   爺爺陪伴系統 · 一鍵啟動' -ForegroundColor Cyan
Write-Host '=====================================' -ForegroundColor Cyan
Write-Host ''

if (Start-Companion) { Write-Host '[1/3] 啟動 companion（前端 + setup）...' -ForegroundColor Yellow }
else                 { Write-Host '[1/3] companion 已在執行' -ForegroundColor DarkGray }

# 先等語音辨識載完再起聲音服務：兩個模型同時載會搶爆 8GB 顯存（錯開尖峰）
Write-Host '[2/3] 等待語音辨識載入（首次約 30-60 秒）...' -ForegroundColor Yellow
Wait-Until 120 { $h = Get-Health 8080 'ready' 5; $h -and $h.whisper.loaded } | Out-Null

if (Start-Voice) { Write-Host '[3/3] 啟動 家人的聲音（首次會下載模型，請耐心）...' -ForegroundColor Yellow }
else             { Write-Host '[3/3] 家人的聲音已在執行' -ForegroundColor DarkGray }
Wait-Until 120 { $v = Get-Health 50000; $v -and $v.ref_loaded } | Out-Null

# 看門狗：服務掛了自動重啟，持續離線就通知家人
if (-not (Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
          Where-Object { $_.CommandLine -like '*watchdog.ps1*' })) {
    Start-Process powershell -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',"$PSScriptRoot\watchdog.ps1" -WindowStyle Hidden
}

$h = Get-Health 8080
Write-Host ''
if ($h -and $h.whisper.loaded) {
    $brain = if ($h.llm.ok) { '就緒' } else { '未連線(檢查 Ollama 或金鑰)' }
    $voice = if ($h.voice.ok -and $h.voice.ref_loaded) { "就緒（$($h.voice.engine)）" }
             elseif ($h.voice.ok) { '還沒設定聲音（到 setup 上傳）' } else { '載入中(先用通用聲)' }
    Write-Host '  系統就緒！' -ForegroundColor Green
    Write-Host "    語音辨識：就緒     大腦：$brain     家人的聲音：$voice" -ForegroundColor White
    Write-Host ''
    Start-Process 'http://localhost:8080/'
    Start-Process 'http://localhost:8080/setup'
    Write-Host '  已為你開啟兩個分頁：' -ForegroundColor Cyan
    Write-Host '    前端（爺爺用）        http://localhost:8080/' -ForegroundColor White
    Write-Host '    家人管理台 setup      http://localhost:8080/setup' -ForegroundColor White
} else {
    Write-Host '  逾時：companion 沒起來。請看 server.err.log' -ForegroundColor Red
}

Write-Host ''
Write-Host '  提示：關掉這個視窗，服務仍在背景執行（看門狗會顧著）。' -ForegroundColor DarkGray
Write-Host '        要完全停止，請雙擊「一鍵停止」。' -ForegroundColor DarkGray
Write-Host ''
Read-Host '  按 Enter 關閉此視窗'
