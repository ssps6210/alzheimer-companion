"""家人的聲音：聲音克隆服務（:50000），companion_web.py 透過 HTTP 呼叫它。

一支程式、兩種引擎，對外是同一套介面：
  POST /tts {text}  → audio/wav（用目前設定的音色克隆）
  GET  /health      /  POST /reload-ref（換音色不用重啟）

引擎（環境變數 VOICE_ENGINE，或 conf.yaml 的 tts.engine）：
  qwen  Qwen3-TTS，NVIDIA 顯卡。快、最像。直接跑在 Windows，不需要 WSL。
  xtts  Coqui XTTS-v2，CPU 也能跑。慢一些（一句數秒到十幾秒），一樣是克隆聲。
        模型是 CPML 授權：僅限非商業用途，家庭照護可以。
  auto  （預設）有 CUDA 顯卡且裝了 qwen-tts 就用 qwen，否則 xtts。

音色來源：voices/active_reference.wav（家人在 /setup 上傳，要先過同意閘門）。
還沒設定音色時 /tts 回 503，companion 會先用通用聲（edge-tts），不會壞。
浮水印：每段克隆語音都經 wm.py 打上 AudioSeal 標記（CPU，不佔顯存）。

啟動：由 scripts/launch.ps1 帶起；手動：venv\\Scripts\\python.exe voice_server.py
"""
import io
import os
import re
import threading

os.environ.setdefault("COQUI_TOS_AGREED", "1")   # 非互動下載 XTTS（CPML 非商業授權）

import numpy as np
import soundfile as sf
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

import wm   # 共用的 AI 浮水印（AudioSeal，CPU）

ROOT = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.environ.get("VOICES_DIR", os.path.join(ROOT, "voices"))
ACTIVE_REF = os.path.join(VOICES_DIR, "active_reference.wav")
LEGACY_REF = os.path.join(ROOT, "father_reference.wav")   # 舊版的本地參考音，沒有 /setup 上傳時才用
PORT = int(os.environ.get("VOICE_PORT", 50000))
SR = 24000   # 兩個引擎都輸出 24kHz


def _conf_engine():
    """conf.yaml 的 tts.engine（沒有檔、沒裝 pyyaml 就回空字串）。"""
    try:
        import yaml
        with open(os.path.join(ROOT, "conf.yaml"), encoding="utf-8") as f:
            return str(((yaml.safe_load(f) or {}).get("tts") or {}).get("engine") or "")
    except Exception:
        return ""


def pick_engine():
    want = (os.environ.get("VOICE_ENGINE") or _conf_engine() or "auto").lower()
    if want in ("qwen", "xtts"):
        return want
    try:
        import torch
        import qwen_tts  # noqa: F401
        if torch.cuda.is_available():
            return "qwen"
    except Exception:
        pass
    return "xtts"


class QwenEngine:
    model_id = os.environ.get("QWEN_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-Base")
    language = "Chinese"
    # 每塊貪婪合併到 10-16 秒的甜蜜區：太短音色還沒鎖定就不像，超過 ~18 秒後半會飄
    max_len = int(os.environ.get("QWEN_MAX_LEN", 58))
    needs_ref_text = True

    def load(self):
        import torch
        from qwen_tts import Qwen3TTSModel
        print(f"載入 {self.model_id}（顯卡）…")
        # flash_attention_2 在 Windows 多半裝不起來，會自動退回 sdpa
        for impl in ("flash_attention_2", "sdpa", "eager"):
            try:
                self.model = Qwen3TTSModel.from_pretrained(
                    self.model_id, device_map="cuda:0", dtype=torch.bfloat16,
                    attn_implementation=impl)
                print(f"Qwen3-TTS 就緒（attn={impl}）")
                return
            except Exception as e:
                print(f"attn={impl} 不可用：{e}")
        raise RuntimeError("Qwen3-TTS 載入失敗")

    def synth(self, text, ref, ref_text, req):
        wavs, _ = self.model.generate_voice_clone(
            text=text, language=(req.language or self.language),
            ref_audio=ref, ref_text=ref_text)
        return np.asarray(wavs[0], dtype=np.float32)


class XttsEngine:
    model_id = os.environ.get("XTTS_MODEL", "tts_models/multilingual/multi-dataset/xtts_v2")
    language = "zh-cn"
    max_len = int(os.environ.get("XTTS_MAX_LEN", 120))   # 過長會被截斷或報錯
    needs_ref_text = False

    def load(self):
        import torch
        from TTS.api import TTS
        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"載入 XTTS-v2（{device}；首次會下載約 1.8GB）…")
        self.model = TTS(model_name=self.model_id, progress_bar=False).to(device)
        print("XTTS 就緒")

    def synth(self, text, ref, ref_text, req):
        wav = self.model.tts(text=text, speaker_wav=ref,
                             language=(req.language_code or self.language))
        return np.asarray(wav, dtype=np.float32)


ENGINE_NAME = pick_engine()
engine = QwenEngine() if ENGINE_NAME == "qwen" else XttsEngine()
loaded = False
ref_audio = None   # 目前生效的參考音（None → /tts 回 503）
ref_text = ""

app = FastAPI(title="voice clone")


def apply_ref():
    """重新讀 voices/active_reference.wav 與逐字稿。逐字稿由 companion 上傳時寫好。"""
    global ref_audio, ref_text
    ref_audio, ref_text = None, ""
    for path in (ACTIVE_REF, LEGACY_REF):
        if not os.path.exists(path):
            continue
        txt = os.path.splitext(path)[0] + ".txt"
        if os.path.exists(txt):
            with open(txt, encoding="utf-8") as f:
                ref_text = f.read().strip()
        if engine.needs_ref_text and not ref_text:
            print(f"⚠ {os.path.basename(path)} 缺同名 .txt 逐字稿，請到 /setup 重新上傳一次")
            continue
        ref_audio = path
        break
    print(f"音色參考：{ref_audio}" if ref_audio else
          "尚未設定音色（到 /setup 上傳一段參考音）→ /tts 暫回 503，companion 用通用聲")
    return ref_audio


def split_text(text, max_len):
    """先切句，再貪婪合併到 max_len 字，讓短句不落單、長句不超過引擎的上限。"""
    if len(text) <= max_len:
        return [text]
    flat = []
    for u in (s.strip() for s in re.split(r"(?<=[。！？!?\n])", text)):
        while len(u) > max_len:
            flat.append(u[:max_len])
            u = u[max_len:]
        if u:
            flat.append(u)
    out = []
    for u in flat:
        if out and len(out[-1]) + len(u) <= max_len:
            out[-1] += u
        else:
            out.append(u)
    return out or [text]


def _load_all():
    global loaded
    try:
        engine.load()
    except Exception as e:
        print(f"⚠ 聲音模型載入失敗：{e}")
        os._exit(1)   # 直接結束，讓看門狗重啟、重啟多次仍失敗就通知家人
    apply_ref()
    wm.load()
    loaded = True


@app.on_event("startup")
def startup():
    # 背景載入：首次下載模型可能要好幾分鐘，這段時間 /health 照樣回應（model_loaded=false），
    # 看門狗才不會把還在下載的服務當成當掉、一直重啟。
    threading.Thread(target=_load_all, daemon=True).start()


@app.get("/health")
def health():
    return {"status": "ok", "engine": ENGINE_NAME,
            "ref_loaded": loaded and ref_audio is not None,   # 有模型且有音色才算就緒
            "model_loaded": loaded, "ref_set": ref_audio is not None,
            "watermark": wm.ok(),
            "sample_rate": wm.WM_SR if wm.ok() else SR, "model": engine.model_id}


@app.post("/reload-ref")
def reload_ref():
    a = apply_ref()
    return {"ok": True, "ref_set": a is not None}


class TTSReq(BaseModel):
    text: str
    speed: float = 1.0
    spk_id: str = ""
    language: str = ""        # Qwen 格式（"English"／"Chinese"）
    language_code: str = ""   # XTTS 格式（"en"／"zh-cn"）


@app.post("/tts")
def tts(req: TTSReq):
    if not loaded:
        raise HTTPException(503, "model not loaded")
    if ref_audio is None:
        raise HTTPException(503, "no reference voice set")
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "empty text")
    try:
        chunks = [engine.synth(p, ref_audio, ref_text, req)
                  for p in split_text(text, engine.max_len)]
    except Exception as e:
        raise HTTPException(500, str(e))
    audio, out_sr = wm.apply(np.concatenate(chunks), SR)   # 未就緒則原樣輸出
    buf = io.BytesIO()
    sf.write(buf, audio, out_sr, format="WAV", subtype="PCM_16")
    return Response(content=buf.getvalue(), media_type="audio/wav")


if __name__ == "__main__":
    print(f"聲音引擎：{ENGINE_NAME}")
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
