# 看門狗：每 30 秒檢查 companion (:8080) 與家人的聲音 (:50000)，掛了就重啟，
# 持續離線就通知家人。一鍵啟動會自動在背景帶起它；手動：
#   powershell -ExecutionPolicy Bypass -File scripts\watchdog.ps1
#
# 為什麼要通知家人：這套系統是給失智長輩用的，它若默默啞掉，長輩不會抱怨、
# 也不知道要找誰——只有家人收到通知才可能去處理。但通知只在「狀態轉換」時發，
# 不會每 30 秒洗一次頻，否則家人乾脆關掉通知，比不通知還糟。
$ErrorActionPreference = 'SilentlyContinue'
. "$PSScriptRoot\common.ps1"
$log = Join-Path $Root 'watchdog.log'
$FAIL_BEFORE_NOTIFY = 3      # 連續失敗幾次才通知（約 90 秒，避開短暫抖動）

function Log($m) { "$(Get-Date -Format 'MM-dd HH:mm:ss')  $m" | Out-File -FilePath $log -Append -Encoding utf8 }
function Tell($text) {
    $sent = Notify-Family $text
    if ($sent) { Log "已通知家人（$($sent -join '+')）：$($text -replace "`n", ' ')" }
}

Log "看門狗啟動（專案：$Root）"
$compFails = 0; $compNotified = $false
$voiceFails = 0; $voiceNotified = $false

while ($true) {
    # ── companion：沒有它長輩完全無法對話 ──
    # 用 /ready：只看程式活著、語音辨識載好了沒。連續兩次沒回應才算掛，避開一時卡頓
    $h = Get-Health 8080 'ready' 10
    if (-not ($h -and $h.whisper.loaded)) { Start-Sleep -Seconds 10; $h = Get-Health 8080 'ready' 10 }
    if (-not ($h -and $h.whisper.loaded)) {
        $compFails++
        Log "companion 無回應（連續 $compFails 次）→ 重啟"
        Stop-Py 'companion_web.py'
        Start-Sleep -Seconds 2
        Start-Companion | Out-Null
        if ($compFails -ge $FAIL_BEFORE_NOTIFY -and -not $compNotified) {
            Tell "🔴 陪伴系統離線`n主程式重啟多次仍未恢復，長輩目前無法對話，請盡快查看電腦。"
            $compNotified = $true
        }
        Start-Sleep -Seconds 90    # 等 Whisper 載完，避免還在載就被判死、連環重啟
        continue
    }
    if ($compNotified) { Tell '🟢 陪伴系統已恢復正常，長輩可以正常對話了。' }
    $compFails = 0; $compNotified = $false

    # ── 家人的聲音：掉了還有通用聲，對話不中斷，但聲音不再像家人 ──
    # 服務有在跑、只是家人還沒上傳聲音，不算故障（重啟也沒用）
    $v = Get-Health 50000 'health' 10
    if (-not $v) { Start-Sleep -Seconds 10; $v = Get-Health 50000 'health' 10 }
    if (-not $v) {
        $voiceFails++
        Log "家人的聲音(:50000) 無回應（連續 $voiceFails 次）→ 重啟（期間走通用聲）"
        Stop-Py 'voice_server.py'
        Start-Voice | Out-Null
        if ($voiceFails -ge $FAIL_BEFORE_NOTIFY -and -not $voiceNotified) {
            Tell "🟡 家人聲音暫時無法使用`n聲音服務重啟多次仍未恢復，長輩現在聽到的是通用聲音（對話仍正常）。方便時請查看電腦。"
            $voiceNotified = $true
        }
        Start-Sleep -Seconds 120   # 模型載入要時間，別連環重啟搶顯存
        continue
    }
    if ($voiceNotified) { Tell '🟢 家人的聲音已恢復。' }
    $voiceFails = 0; $voiceNotified = $false

    Start-Sleep -Seconds 30
}
