"""設定：.env、conf.yaml、語言包。其他模組都從這裡讀，import 時就決定好。

優先序（後者蓋前者）：
  內建 DEFAULTS < conf.yaml
  lang/zh-TW.yaml < lang/<language>.yaml（沒翻到的鍵沿用中文，不會變空白）
人設：語言包的 persona < conf.yaml characters.<名字>.persona（家人自己改寫的優先）
"""
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")
LANG_DIR = os.path.join(ROOT, "lang")

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _load_env():
    """讀 .env（不覆蓋已經設好的環境變數）。值不要加引號。"""
    if not os.path.exists(ENV_PATH):
        return
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_env()

DEFAULTS = {
    # device: auto → 有 CUDA 顯卡就用顯卡（medium／float16），沒有就 CPU（small／int8）
    "asr": {"model": "", "device": "auto", "compute_type": "",
            # 長輩說話慢、句中會停頓想字：400ms 就切句，常把一句話切成兩半
            "vad_min_silence_ms": 1000, "beam_size": 5, "hotwords": []},
    # 預設用本機模型：不需要金鑰，對話文字也不會離開這台電腦。連不上才退到雲端備援。
    "llm": {"base_url": "http://localhost:11434/v1", "model": "qwen3:4b-instruct",
            "api_key_env": "", "temperature": 0.7, "max_tokens": 80, "timeout": 30,
            "disable_thinking": True, "reasoning_effort": "",
            "fallback_base_url": "https://integrate.api.nvidia.com/v1",
            "fallback_model": "nvidia/nemotron-3-ultra-550b-a55b",
            "fallback_api_key_env": "NVIDIA_API_KEY"},
    "tts": {"url": "http://localhost:50000", "timeout": 0, "edge_voice": ""},
    "memory": {"max_history": 10, "persist": True, "summary_trigger": 24},
    "notify": {"telegram_token_env": "TELEGRAM_BOT_TOKEN", "telegram_chat_env": "TELEGRAM_CHAT_ID",
               "line_token_env": "LINE_CHANNEL_ACCESS_TOKEN", "line_to_env": "LINE_TO",
               "daily_summary_hour": 20, "inactivity_alert_hour": -1},
    "language": "zh-TW",
    "active_character": "grandson",
    "characters": {},
}

# 舊版 conf.yaml 的鍵名（聲音服務早期是 CosyVoice）。讀得懂，不必逼使用者改檔。
_LEGACY_TTS = {"cosyvoice_timeout": "timeout"}


def _deep_merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _deep_merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _read_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config():
    path = os.path.join(ROOT, "conf.yaml")
    user = {}
    if os.path.exists(path):
        try:
            user = _read_yaml(path)
            print(f"設定檔載入：{path}")
        except Exception as e:
            print(f"conf.yaml 讀取失敗，改用內建預設：{e}")
    tts = dict(user.get("tts") or {})
    for old, new in _LEGACY_TTS.items():
        if old in tts:
            tts.setdefault(new, tts.pop(old))
    if "cosyvoice_url" in tts:   # 舊鍵是完整的 /tts 網址，新鍵只到 port
        tts.setdefault("url", tts.pop("cosyvoice_url").rsplit("/tts", 1)[0])
    tts.pop("cosyvoice_health", None)
    if tts:
        user["tts"] = tts
    cfg = _deep_merge(DEFAULTS, user)
    # 環境變數可臨時指定語言、不必改 conf.yaml——測試要輪流驗三個語言包的護欄
    if os.environ.get("COMPANION_LANGUAGE"):
        cfg["language"] = os.environ["COMPANION_LANGUAGE"]
    return cfg


def load_language(code):
    """zh-TW 當底，再疊上指定語言。"""
    lang = _read_yaml(os.path.join(LANG_DIR, "zh-TW.yaml"))
    if code and code not in ("zh-TW", "zh-Hant", "zh"):
        path = os.path.join(LANG_DIR, f"{code}.yaml")
        if os.path.exists(path):
            try:
                lang = _deep_merge(lang, _read_yaml(path))
                print(f"語言包載入：{code}（{lang.get('name', code)}）")
            except Exception as e:
                print(f"語言包 {code} 讀取失敗，改用繁體中文：{e}")
        else:
            print(f"⚠ 找不到語言包 {code}（{path}），改用繁體中文")
    return lang


CFG = load_config()
LANG = load_language(CFG["language"])
SAFETY = LANG.get("safety") or {}


def _cuda_available():
    try:
        import ctranslate2   # faster-whisper 自帶
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# ── 語音辨識 ──
_asr = CFG["asr"]
ASR_DEVICE = _asr["device"] if _asr["device"] != "auto" else ("cuda" if _cuda_available() else "cpu")
_on_gpu = ASR_DEVICE == "cuda"
ASR_MODEL = _asr["model"] or ("medium" if _on_gpu else "small")
ASR_COMPUTE = _asr["compute_type"] or ("float16" if _on_gpu else "int8")
ASR_LANG = LANG.get("asr_language") or "zh"
ASR_MIN_SILENCE_MS = int(_asr["vad_min_silence_ms"])
ASR_BEAM = int(_asr["beam_size"])
ASR_HOTWORDS = " ".join(str(w) for w in (_asr.get("hotwords") or []) if w)

# ── 聲音服務 ──
TTS_BASE = CFG["tts"]["url"].rstrip("/")
# 逾時要比最慢的情況長，不然長輩永遠聽不到克隆聲。8GB 顯卡同時放 Whisper、Qwen、
# Ollama 時實測一句要 30-40 秒；CPU 上 XTTS 也差不多
TTS_TIMEOUT = int(CFG["tts"]["timeout"] or (60 if _on_gpu else 90))
EDGE_VOICE = CFG["tts"]["edge_voice"] or LANG.get("edge_voice") or "zh-TW-YunJheNeural"
# 兩種格式都送：Qwen 吃 "Chinese"／"English"，XTTS 吃 "zh-cn"／"en"
TTS_LANG = LANG.get("tts_language") or ""
TTS_LANG_CODE = LANG.get("tts_language_xtts") or ""

# ── 人設 ──
CHARACTERS = {}
for _name, _txt in (LANG.get("persona") or {}).items():
    CHARACTERS[_name] = {"persona": _txt}
for _name, _c in (CFG["characters"] or {}).items():
    _c = dict(_c or {})
    if "cosyvoice_spk" in _c:
        _c.setdefault("voice_spk", _c.pop("cosyvoice_spk"))
    CHARACTERS[_name] = _deep_merge(CHARACTERS.get(_name, {}), _c)
ACTIVE_CHARACTER = CFG["active_character"]
if ACTIVE_CHARACTER not in CHARACTERS or not CHARACTERS[ACTIVE_CHARACTER].get("persona"):
    print(f"⚠ 找不到人設 '{ACTIVE_CHARACTER}'，改用 grandson")
    ACTIVE_CHARACTER = "grandson"
CHARACTER = CHARACTERS[ACTIVE_CHARACTER]

# ── 介面翻譯（套在 pages/*.html 上）──
UI_MAP = LANG.get("ui") or {}
_UI_KEYS = sorted(UI_MAP, key=len, reverse=True)   # 長字串先換，免得短字串把長的切壞


def t(s):
    """把介面字串換成目前語言。沒有對照就原樣留著（＝退回中文，不會空白）。"""
    for k in _UI_KEYS:
        if k in s:
            s = s.replace(k, UI_MAP[k])
    return s


PORT = int(os.environ.get("COMPANION_PORT", 8080))
