# 一鍵停止：看門狗 → companion → 家人的聲音（先停看門狗，不然它會把服務又拉起來）
$ErrorActionPreference = 'SilentlyContinue'
. "$PSScriptRoot\common.ps1"
try { $Host.UI.RawUI.WindowTitle = '爺爺陪伴系統 · 停止' } catch {}

Write-Host ''
Write-Host '=====================================' -ForegroundColor Cyan
Write-Host '   爺爺陪伴系統 · 停止' -ForegroundColor Cyan
Write-Host '=====================================' -ForegroundColor Cyan
Write-Host ''

Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -like '*watchdog.ps1*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Write-Host '  已停止 看門狗' -ForegroundColor Yellow

Stop-Py 'companion_web.py'
Write-Host '  已停止 companion（前端 + setup）' -ForegroundColor Yellow

Stop-Py 'voice_server.py'
Write-Host '  已停止 家人的聲音' -ForegroundColor Yellow

$n = Get-Process ngrok
if ($n) { $n | Stop-Process -Force; Write-Host '  已停止 ngrok 通道' -ForegroundColor Yellow }

Write-Host ''
Write-Host '  全部停止完成。' -ForegroundColor Green
Write-Host ''
Read-Host '  按 Enter 關閉此視窗'
