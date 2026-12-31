"""說話：呼叫聲音服務（voice_server.py）合成家人的聲音，失敗就退回通用聲（edge-tts）。
也負責設定、撤回克隆聲音（同意閘門、品質把關）。"""
import glob
import hashlib
import json
import os
import time
import wave

import numpy as np
import requests
from fastapi.concurrency import run_in_threadpool

from . import config

try:
    import edge_tts
except ImportError:
    edge_tts = None

CACHE_MAX = 64
cache = {}   # 回覆文字 → (音訊, media)；長輩常重複問，同一句不必再合成

# ── 聲音同意閘門 ──
# 錄音本人要在同一段錄音裡唸同意聲明：說話者＝同意者，把「同意」綁死在「這把聲音」上。
CONSENT_REQUIRED = os.environ.get("CONSENT_REQUIRED", "1") != "0"
CONSENT_PHRASE = config.SAFETY["consent_phrase"]
CONSENT_KEYS = tuple(config.SAFETY["consent_keys"])


def voices_dir():
    return os.path.join(config.ROOT, "voices")


def health():
    try:
        r = requests.get(config.TTS_BASE + "/health", timeout=3)
        r.raise_for_status()
        d = r.json()
        return {"ok": True, "engine": d.get("engine") or d.get("backend") or "",
                "ref_loaded": d.get("ref_loaded"), "watermark": d.get("watermark"),
                "sample_rate": d.get("sample_rate")}
    except Exception as e:
        return {"ok": False, "error": f"聲音服務（voice_server.py）沒在跑：{e}"}


async def _edge(text):
    """通用聲 → MP3（瀏覽器用 decodeAudioData 解得開）。"""
    if edge_tts is None:
        raise RuntimeError("edge-tts 沒裝（pip install edge-tts）")
    buf = bytearray()
    async for chunk in edge_tts.Communicate(text, config.EDGE_VOICE).stream():
        if chunk["type"] == "audio":
            buf.extend(chunk["data"])
    if not buf:
        raise RuntimeError("edge-tts 沒有回傳音訊")
    return bytes(buf)


async def speak(text, spk_id="", use_cache=True):
    """回 (音訊, media) 或 None（兩種聲音都失敗）。只快取克隆聲：
    通用聲不快取，克隆聲恢復後才會改回家人的聲音。"""
    if use_cache and text in cache:
        return cache[text]
    try:
        r = await run_in_threadpool(lambda: requests.post(
            config.TTS_BASE + "/tts",
            json={"text": text, "speed": 1.0, "language": config.TTS_LANG,
                  "language_code": config.TTS_LANG_CODE, "spk_id": spk_id},
            timeout=config.TTS_TIMEOUT))
        if r.status_code == 200 and r.content:
            if use_cache:
                if len(cache) >= CACHE_MAX:
                    cache.pop(next(iter(cache)))
                cache[text] = (r.content, "audio/wav")
            return r.content, "audio/wav"
        print(f"聲音服務回應 {r.status_code}，改用通用聲")
    except Exception as e:
        print(f"聲音服務連不上，改用通用聲：{e}")
    try:
        return await _edge(text), "audio/mpeg"
    except Exception as e:
        print(f"通用聲也失敗：{e}")
        return None


def _reload_service():
    try:
        r = requests.post(config.TTS_BASE + "/reload-ref", timeout=30)
        return r.status_code == 200 and bool(r.json().get("ref_set"))
    except Exception:
        return False


def quality_problem(wav, sr=24000):
    """參考音有問題就回一句「照著做就能改善」的說明，沒問題回 None。
    家人常常錄了就上傳，直到長輩聽見奇怪的聲音才發現錄壞了。"""
    n = len(wav)
    if n == 0:
        return "這個音檔沒有聲音，請換一個檔案。"
    dur = n / sr
    if dur < 8:
        return f"這段錄音只有 {dur:.0f} 秒，太短了，聲音會不像。請錄 10–30 秒再上傳。"
    if dur > 180:
        return f"這段錄音長達 {dur/60:.0f} 分鐘。請剪成 10–30 秒最自然的一段再上傳。"
    peak = float(np.abs(wav).max())
    rms = float(np.sqrt(np.mean(np.square(wav))))
    if peak < 0.05 or rms < 0.01:
        return "錄音太小聲了，聽起來會模糊。請靠近麥克風、或把錄音音量調大，重錄一次。"
    if float(np.mean(np.abs(wav) > 0.99)) > 0.01:
        return "錄音有破音（音量過大導致失真）。請離麥克風遠一點、或把音量調小，重錄一次。"
    win = int(sr * 0.02)   # 20ms 一格，看有多少格幾乎沒聲音
    frames = wav[:n - n % win].reshape(-1, win) if n >= win else wav.reshape(1, -1)
    frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
    if float(np.mean(frame_rms < max(0.01, peak * 0.05))) > 0.6:
        return ("這段錄音有超過一半是空白或雜訊，可用的人聲太少。"
                "請在安靜的地方連續說 10–30 秒，中間不要有長時間停頓。")
    return None


def consent_heard(transcript):
    said = (transcript or "").lower()
    return all(k.lower() in said for k in CONSENT_KEYS)


def save_reference(wav24, transcript, affirmed):
    """寫入 voices/active_reference.wav（24k PCM16）、逐字稿、同意紀錄，叫聲音服務重載。
    回是否重載成功。"""
    vdir = voices_dir()
    ref = os.path.join(vdir, "active_reference.wav")
    pcm = (np.clip(wav24, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    with wave.open(ref, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm)
    with open(os.path.join(vdir, "active_reference.txt"), "w", encoding="utf-8") as f:
        f.write(transcript)
    if CONSENT_REQUIRED:
        with open(ref, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        rec = {"phrase": CONSENT_PHRASE, "spoken_in_voice": True, "affirmed": affirmed,
               "transcript": transcript, "ref_sha256": digest, "ts": int(time.time())}
        with open(os.path.join(vdir, "active_reference.consent.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    cache.clear()   # 不然會續播舊音色的快取
    return _reload_service()


def revoke():
    """撤回克隆聲音：刪參考音、逐字稿、同意紀錄，只留一行撤回紀錄（時間＋指紋，不含聲音）。

    同意必須撤得回來：捐聲的家人改變心意、或過世後家人決定不再用這個聲音，都應該一鍵就能停。"""
    vdir = voices_dir()
    digest = ""
    try:
        with open(os.path.join(vdir, "active_reference.consent.json"), encoding="utf-8") as f:
            digest = json.load(f).get("ref_sha256", "")
    except Exception:
        pass
    removed = []
    for p in glob.glob(os.path.join(vdir, "active_reference*")):
        try:
            os.remove(p)
            removed.append(os.path.basename(p))
        except OSError as e:
            print(f"撤回時刪不掉 {os.path.basename(p)}：{e}")
    if not removed:
        return removed
    try:
        with open(os.path.join(vdir, "revocations.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": int(time.time()), "ref_sha256": digest,
                                "removed": removed}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    _reload_service()
    cache.clear()
    print(f"［克隆聲音已撤回］刪除 {len(removed)} 個檔案")
    return removed
