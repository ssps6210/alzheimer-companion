# 阿茲海默陪伴者 · 一鍵安裝（Windows，不需要 WSL）
# 用法：在專案資料夾按右鍵「用 PowerShell 執行」，或：
#   powershell -ExecutionPolicy Bypass -File install.ps1          # 自動偵測顯卡
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Cpu     # 有顯卡也用 CPU 版聲音
param([switch]$Cpu)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host ''
Write-Host '======================================' -ForegroundColor Cyan
Write-Host '  阿茲海默陪伴者 · 安裝' -ForegroundColor Cyan
Write-Host '======================================' -ForegroundColor Cyan
Write-Host '  卡住？先讀 docs\安裝指南.md（手把手 + 常見問題）' -ForegroundColor DarkGray
Write-Host ''

# --- 0) 前置檢查 ---
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host '✗ 缺少 python' -ForegroundColor Red
    Write-Host '   → 到 python.org 裝 Python 3.10–3.12，安裝時勾「Add python.exe to PATH」，裝完重開這個視窗' -ForegroundColor Yellow
    exit 1
}
$pyver = (python -c "import sys;print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null)
if ($pyver -and ([version]$pyver -lt [version]'3.10')) {
    Write-Host "⚠ 你的 Python 是 $pyver，建議 3.10 以上（可能有相容問題）" -ForegroundColor Yellow
}

# 有 NVIDIA 顯卡 → 聲音用 Qwen3-TTS（快、最像）；沒有 → XTTS（CPU，慢一些，一樣是克隆聲）
$gpu = $null
if (-not $Cpu -and (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    $gpu = (nvidia-smi --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
}
if ($gpu) { Write-Host "✓ 顯卡：$gpu → 聲音用 Qwen3-TTS" -ForegroundColor Green }
else      { Write-Host '• 沒有 NVIDIA 顯卡（或指定了 -Cpu）→ 聲音用 XTTS（CPU）' -ForegroundColor Yellow }

$py  = '.\venv\Scripts\python.exe'
$pip = '.\venv\Scripts\pip.exe'

# --- 1) 主程式 ---
Write-Host '[1/4] 建立 venv + 裝主程式依賴...' -ForegroundColor Yellow
if (-not (Test-Path venv)) { python -m venv venv }
& $py -m pip install --upgrade pip -q
& $pip install -q -r requirements.txt
Write-Host '  ✓ 主程式依賴完成' -ForegroundColor Green

# --- 2) 家人的聲音（會下載數 GB） ---
Write-Host '[2/4] 聲音克隆（torch + 引擎，會下載數 GB，請耐心）...' -ForegroundColor Yellow
if ($gpu) {
    & $pip install -q torch torchaudio --index-url https://download.pytorch.org/whl/cu126
    & $pip install -q qwen-tts
} else {
    & $pip install -q torch torchaudio
    & $pip install -q coqui-tts
}
& $pip install -q -r requirements-voice.txt
Write-Host '  ✓ 聲音克隆完成' -ForegroundColor Green

# --- 3) 設定檔 ---
Write-Host '[3/4] 設定檔...' -ForegroundColor Yellow
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host '  已建立 .env' -ForegroundColor Cyan }
if (-not (Test-Path conf.yaml)) { Copy-Item conf.example.yaml conf.yaml; Write-Host '  已建立 conf.yaml' -ForegroundColor Cyan }

# --- 4) 本機大腦（可選：沒裝 Ollama 就跳過，改用雲端備援） ---
Write-Host '[4/4] 本機大腦...' -ForegroundColor Yellow
$ollamaModel = 'qwen3:4b-instruct'
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    if ($gpu) {
        # 8GB 顯卡上，語音辨識＋聲音克隆已經吃掉大部分顯存。保留一點給它們，
        # Ollama 才會把大腦剩下的部分「溢出」到記憶體，而不是硬搶同一張卡把系統撐爆。
        if (-not [Environment]::GetEnvironmentVariable('OLLAMA_GPU_OVERHEAD', 'User')) {
            [Environment]::SetEnvironmentVariable('OLLAMA_GPU_OVERHEAD', '2147483648', 'User')  # 2GB
            Write-Host '  ✓ 已保留 2GB 顯存給語音辨識／聲音克隆（下次啟動 Ollama 生效）' -ForegroundColor Green
        }
        # KV cache 用 q8_0 量化：記憶體砍半、品質損失可忽略
        if (-not [Environment]::GetEnvironmentVariable('OLLAMA_KV_CACHE_TYPE', 'User')) {
            [Environment]::SetEnvironmentVariable('OLLAMA_KV_CACHE_TYPE', 'q8_0', 'User')
            Write-Host '  ✓ KV cache 改用 q8_0 量化' -ForegroundColor Green
        }
    }
    Write-Host "  下載 $ollamaModel（幾 GB，請耐心）..." -ForegroundColor Yellow
    ollama pull $ollamaModel
    Write-Host '  ✓ 本機大腦就緒——不需要任何金鑰，對話文字不會離開這台電腦' -ForegroundColor Green
} else {
    Write-Host '  未偵測到 Ollama，略過（不影響安裝）' -ForegroundColor DarkGray
    Write-Host '    想要「不用金鑰、對話文字不出門」：到 https://ollama.com 裝好後' -ForegroundColor DarkGray
    Write-Host "    重跑這支腳本，或自己跑一次：ollama pull $ollamaModel" -ForegroundColor DarkGray
    Write-Host '    暫時沒裝也能用：打開 .env 填 NVIDIA_API_KEY（build.nvidia.com 免費申請）當雲端備援' -ForegroundColor DarkGray
}

Write-Host ''
Write-Host '✅ 安裝完成！雙擊「一鍵啟動.bat」即可開始。' -ForegroundColor Green
Write-Host ''
Read-Host '按 Enter 關閉'
