"""網頁伺服器：長輩的畫面（/）、家人管理台（/setup）、對話（/interact）。

一次對話的路線：
  語音 → 文字（Whisper，本機）→ 記下來 → 判斷要不要通知家人
  → 固定句（家人親口錄的）命中就直接播
  → 喪親、疑似詐騙：程式直接回固定那一句
  → 其餘交給大腦，回覆過護欄 → 家人的聲音（克隆，失敗用通用聲）
"""
import base64
import hmac
import io
import json
import os
import secrets
import socket
import threading
import time
import urllib.parse
import uuid
from datetime import datetime

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from faster_whisper import WhisperModel

from . import config, family, guards, llm, memory, notify, phrases, voice

try:   # App「自動尋找電腦」用的 mDNS；裝不了就退回手動輸入網址
    from zeroconf import ServiceInfo, Zeroconf
except ImportError:
    Zeroconf = None
try:   # /setup 的連線 QR code；裝不了就退回純文字網址
    import qrcode
    import qrcode.image.svg
except ImportError:
    qrcode = None

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pages")
PHOTOS_DIR = os.path.join(config.ROOT, "photos")
UI_STATE_FILE = os.path.join(config.ROOT, "ui_state.json")   # 家人在 /setup 設的預設說話模式
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".webp")
PHOTO_MAX_BYTES = 20 * 1024 * 1024
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".webm")
AUDIO_MAX_BYTES = 50 * 1024 * 1024
# 前端的逾時要比後端最慢的情況長，不然伺服器還在做、平板已經放棄了
CLIENT_TIMEOUT_MS = (llm.TIMEOUT + config.TTS_TIMEOUT + 15) * 1000

whisper = None

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"], expose_headers=["X-User-Text", "X-Reply-Text"])


def _page(name):
    with open(os.path.join(PAGES, name), encoding="utf-8") as f:
        return config.t(f.read())


def _load_talk_mode():
    try:
        with open(UI_STATE_FILE, encoding="utf-8") as f:
            m = json.load(f).get("talk_mode", "hold")
        return m if m in ("hold", "auto") else "hold"   # 這個值會插進 JS，一定要驗
    except Exception:
        return "hold"


talk_mode = _load_talk_mode()   # 'hold'=按住說話 / 'auto'=自動連續對話


# ── /setup 的密碼保護 ──
# 家人管理台讀得到長輩的完整對話記錄，是整套系統最私密的東西，一定要有鎖。
# 沒設密碼就自動產生一組寫進 .env、啟動時印出來。長輩畫面（/）刻意不加鎖：
# 長輩不可能輸入密碼，而那個畫面本來就沒有私密內容。
def _ensure_setup_password():
    pw = os.environ.get("SETUP_PASSWORD", "").strip()
    if pw:
        return pw
    pw = secrets.token_urlsafe(9)
    try:
        with open(config.ENV_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n# 家人管理台 /setup 的密碼（首次啟動自動產生，可自行改成好記的）\n"
                    f"SETUP_PASSWORD={pw}\n")
        print(f"\n{'=' * 54}\n  已為家人管理台產生密碼（也寫進 .env 了）：\n"
              f"    帳號：family    密碼：{pw}\n"
              f"  第一次開 /setup 時輸入，瀏覽器會記住。\n{'=' * 54}\n")
    except Exception as e:
        print(f"⚠ 無法寫入 .env（{e}）。本次密碼：family / {pw}")
    os.environ["SETUP_PASSWORD"] = pw
    return pw


SETUP_USER = os.environ.get("SETUP_USER", "family")
SETUP_PASSWORD = _ensure_setup_password()


@app.middleware("http")
async def _guard_setup(request: Request, call_next):
    """用 middleware 而不是逐一加裝飾器：以後新增 /setup/xxx 會自動受保護。"""
    if request.url.path.startswith("/setup"):
        ok = False
        auth = request.headers.get("authorization", "")
        if auth.startswith("Basic "):
            try:
                user, _, pw = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
                ok = hmac.compare_digest(user, SETUP_USER) and hmac.compare_digest(pw, SETUP_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, content="家人管理台需要密碼",
                            headers={"WWW-Authenticate": 'Basic realm="Family console"'})
    return await call_next(request)


def _advertise_mdns():
    """在區網廣播這台電腦，讓 App 的「自動尋找電腦」不用手打 IP。失敗只印一行，不影響其他功能。"""
    if Zeroconf is None:
        print("mDNS 廣播未啟用（缺 zeroconf，App 自動尋找會找不到；pip install zeroconf 可補上）")
        return
    try:
        ip = _local_ip()
        info = ServiceInfo("_eldercompanion._tcp.local.", "陪伴系統._eldercompanion._tcp.local.",
                           addresses=[socket.inet_aton(ip)], port=config.PORT,
                           properties={"path": "/"})
        Zeroconf().register_service(info)
        print(f"mDNS 廣播中：App「自動尋找電腦」找得到這台（{ip}:{config.PORT}）")
    except Exception as e:
        print(f"mDNS 廣播失敗（不影響其他功能）：{e}")


def _local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))   # 不會真的送封包，只是借路由表問「我對外的 IP 是哪個」
        return s.getsockname()[0]
    finally:
        s.close()


@app.on_event("startup")
async def startup():
    global whisper
    # zeroconf 在 VPN／虛擬網卡下可能卡住：丟背景執行緒，絕不拖累核心服務
    threading.Thread(target=_advertise_mdns, daemon=True).start()
    if not llm.API_KEY and not llm.IS_LOCAL:
        print("⚠ 雲端大腦需要金鑰，但沒設定 → 大腦會無法回應")
    if not notify.configured():
        print("（未設定 Telegram 或 LINE，家人通知／每日摘要停用）")
    phrases.load()
    memory.load()
    memory.load_patterns()
    family.load()
    notify.start_schedules()
    print(f"載入 Whisper（{config.ASR_MODEL}，{config.ASR_DEVICE}）...")
    whisper = WhisperModel(config.ASR_MODEL, device=config.ASR_DEVICE,
                           compute_type=config.ASR_COMPUTE)
    print("Whisper 就緒")


# ── 長輩的畫面與狀態 ──

@app.get("/")
async def index():
    return HTMLResponse(_page("companion.html")
                        .replace("__CLIENT_TIMEOUT_MS__", str(CLIENT_TIMEOUT_MS))
                        .replace("__DEFAULT_MODE__", talk_mode))


@app.get("/health")
async def health():
    """每一段各自回報，架設時一眼看出哪裡斷了。"""
    def _check_llm():
        if not llm.API_KEY and not llm.IS_LOCAL:
            return {"ok": False, "error": "雲端大腦需要金鑰，但 .env 沒設定"}
        try:
            t = time.time()
            llm.content_of(llm.post(llm.request_body(
                [{"role": "user", "content": "嗨"}], max_tokens=1), timeout=8))
            return {"ok": True, "model": llm.MODEL, "latency_ms": int((time.time() - t) * 1000)}
        except Exception as e:
            return {"ok": False, "model": llm.MODEL, "error": str(e)}

    brain = await run_in_threadpool(_check_llm)
    tts = await run_in_threadpool(voice.health)
    asr = {"loaded": whisper is not None, "size": config.ASR_MODEL, "device": config.ASR_DEVICE}
    status = ("error" if not asr["loaded"] or not brain["ok"]   # 核心斷了，無法回應
              else "degraded" if not tts["ok"]                  # 能用，但只有通用聲
              else "ok")
    return {"status": status, "whisper": asr, "llm": brain, "voice": tts,
            "cosyvoice": tts,   # 舊版平板 App 讀這個鍵，保留到大家都更新 App 為止
            "edge_tts": {"available": voice.edge_tts is not None},
            "phrases": len(phrases.PHRASES),
            "llm_key_set": bool(llm.API_KEY) or llm.IS_LOCAL,   # 本機模型不需要金鑰
            "llm_is_local": llm.IS_LOCAL, "llm_key_env": llm.KEY_ENV}


@app.get("/ready")
async def ready():
    """給看門狗用的輕量檢查：只看程式活著、語音辨識載好了沒，不去問大腦和聲音服務。
    /health 會真的呼叫大腦，一次要好幾秒，看門狗拿它判斷生死會把好好的服務誤殺。"""
    return {"whisper": {"loaded": whisper is not None}}


@app.post("/reload-phrases")
async def reload_phrases():
    phrases.load()
    return {"phrases": len(phrases.PHRASES)}


@app.get("/photos")
async def list_photos():
    try:
        files = sorted(f for f in os.listdir(PHOTOS_DIR) if f.lower().endswith(PHOTO_EXTS))
    except Exception:
        files = []
    return [f"/photos/{urllib.parse.quote(f)}" for f in files]


def _file_response(path, media):
    if not os.path.isfile(path):   # isfile：".." 會解析成資料夾 → 404，不是 500
        raise HTTPException(status_code=404, detail="not found")
    with open(path, "rb") as f:
        return Response(content=f.read(), media_type=media)


@app.get("/photos/{fname}")
async def get_photo(fname: str):
    p = os.path.join(PHOTOS_DIR, os.path.basename(fname))   # basename：擋路徑穿越
    ext = os.path.splitext(p)[1].lower().lstrip(".")
    return _file_response(p, {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                              "webp": "image/webp"}.get(ext, "application/octet-stream"))


# ── 家人管理台 ──

async def _read_upload(upload, max_bytes, allowed_exts, what="檔案"):
    """邊讀邊算大小：一次 read() 會先把超大檔整包塞進記憶體，才有機會判斷它太大。"""
    ext = (os.path.splitext(upload.filename or "")[1] or "").lower()
    if allowed_exts and ext not in allowed_exts:
        raise HTTPException(status_code=400,
                            detail=f"不支援這種{what}格式（可用：{'、'.join(allowed_exts)}）")
    buf, size = [], 0
    while chunk := await upload.read(1024 * 1024):
        size += len(chunk)
        if size > max_bytes:
            raise HTTPException(status_code=400, detail=f"{what}太大（上限 {max_bytes // 1048576}MB）")
        buf.append(chunk)
    return b"".join(buf), ext


@app.get("/setup")
async def setup_page():
    return HTMLResponse(_page("setup.html"))


@app.get("/setup/qr")
async def setup_qr(request: Request):
    """連線網址的 QR code：App 的「掃碼連線」對著螢幕掃就好。家人用哪個網址開 /setup 就編碼哪個。"""
    if qrcode is None:
        raise HTTPException(status_code=501, detail="QR 功能未啟用（伺服器缺 qrcode 套件，可 pip install qrcode）")
    buf = io.BytesIO()
    qrcode.make(str(request.base_url), image_factory=qrcode.image.svg.SvgImage, box_size=8).save(buf)
    return Response(content=buf.getvalue(), media_type="image/svg+xml")


@app.get("/setup/talk-mode")
async def get_talk_mode():
    return {"talk_mode": talk_mode}


@app.post("/setup/talk-mode")
async def set_talk_mode(mode: str = Form(...)):
    global talk_mode
    talk_mode = mode if mode in ("hold", "auto") else "hold"
    try:
        with open(UI_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"talk_mode": talk_mode}, f)
    except Exception:
        pass
    return {"ok": True, "talk_mode": talk_mode}


@app.post("/setup/upload-photo")
async def setup_upload_photo(photo: UploadFile = File(...)):
    """家人上傳老照片（閒置時懷舊輪播）。檔名前綴時間，輪播大致照上傳先後。"""
    os.makedirs(PHOTOS_DIR, exist_ok=True)
    data, ext = await _read_upload(photo, PHOTO_MAX_BYTES, PHOTO_EXTS, "圖片")
    if len(data) < 100:
        raise HTTPException(status_code=400, detail="圖片是空的")
    fname = f"{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    with open(os.path.join(PHOTOS_DIR, fname), "wb") as f:
        f.write(data)
    return {"ok": True, "file": fname, "bytes": len(data)}


@app.post("/setup/delete-photo")
async def setup_delete_photo(fname: str = Form(...)):
    p = os.path.join(PHOTOS_DIR, os.path.basename(fname))
    if os.path.isfile(p):
        os.remove(p)
    return {"ok": True}


@app.get("/setup/phrases")
async def setup_list_phrases():
    rules = phrases.rules()
    for r in rules:
        r["has_audio"] = os.path.exists(os.path.join(phrases.DIR, r.get("file", "")))
    return rules


@app.post("/setup/upload-phrase")
async def setup_upload_phrase(file: str = Form(...), audio: UploadFile = File(...)):
    """存一句固定句的錄音，立刻生效（不用重啟）。"""
    name = os.path.basename(file)
    data, _ = await _read_upload(audio, AUDIO_MAX_BYTES, AUDIO_EXTS, "音檔")
    with open(os.path.join(phrases.DIR, name), "wb") as f:
        f.write(data)
    phrases.load()
    return {"ok": True, "file": name, "bytes": len(data), "phrases": len(phrases.PHRASES)}


@app.get("/setup/phrase-audio/{fname}")
async def setup_phrase_audio(fname: str):
    p = os.path.join(phrases.DIR, os.path.basename(fname))
    return _file_response(p, phrases.media_type(p))


@app.post("/setup/set-voice")
async def setup_set_voice(audio: UploadFile = File(...), ref_text: str = Form(""),
                          consent: str = Form("")):
    """家人上傳一段參考音 → 設為克隆音色（聲音服務熱重載，不用重啟）。

    同意閘門：要勾選確認，而且錄音本人要在錄音裡唸同意聲明。"""
    if voice.CONSENT_REQUIRED and not consent.strip():
        raise HTTPException(status_code=400,
                            detail="請先勾選下方的同意聲明（確認你是本人或已取得本人同意），才能設定聲音。")
    vdir = voice.voices_dir()
    os.makedirs(vdir, exist_ok=True)
    raw, ext = await _read_upload(audio, AUDIO_MAX_BYTES, AUDIO_EXTS, "音檔")
    if len(raw) < 2000:
        raise HTTPException(status_code=400, detail="音檔太短或空的")
    up = os.path.join(vdir, "active_reference_upload" + (ext or ".wav"))
    with open(up, "wb") as f:
        f.write(raw)
    from faster_whisper.audio import decode_audio
    try:
        try:
            wav24 = await run_in_threadpool(lambda: decode_audio(up, sampling_rate=24000))
        except Exception as e:
            print(f"音檔解碼失敗：{e}")   # 不回原始例外：訊息會帶本機路徑
            raise HTTPException(status_code=400, detail="讀不了這個音檔，請換成 wav / mp3 / m4a 再試一次")
        # 品質把關放在覆蓋既有音色、跑 Whisper 之前
        problem = voice.quality_problem(wav24)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
        # 逐字稿：家人填了就用；否則用這裡的 Whisper 轉（聲音服務就不必再載一個模型）
        transcript = (ref_text or "").strip()
        if not transcript and whisper is not None:
            wav16 = await run_in_threadpool(lambda: decode_audio(up, sampling_rate=16000))

            def _tx():
                segs, _ = whisper.transcribe(wav16, language=config.ASR_LANG, vad_filter=True)
                return "".join(s.text for s in segs).strip()

            transcript = await run_in_threadpool(_tx)
        if voice.CONSENT_REQUIRED and not voice.consent_heard(transcript + " " + (ref_text or "")):
            raise HTTPException(status_code=400, detail=(
                f"為了防止聲音被冒用：請在錄音的最開頭先清楚唸這句同意聲明，再自然說話——"
                f"「{voice.CONSENT_PHRASE}」。沒聽到這句，聲音不會被設定。"))
        reloaded = voice.save_reference(wav24, transcript, consent.strip())
        return {"ok": True, "ref_text": transcript, "reloaded": reloaded}
    finally:
        try:
            os.remove(up)
        except OSError:
            pass


@app.post("/setup/revoke-voice")
async def setup_revoke_voice():
    removed = await run_in_threadpool(voice.revoke)
    if not removed:
        return {"ok": True, "removed": [], "message": "目前沒有設定克隆聲音"}
    return {"ok": True, "removed": removed}


@app.post("/setup/tts-preview")
async def setup_tts_preview(text: str = Form(...)):
    """家人打任何一句話，聽聽看現在的聲音。"""
    reply = text.strip()
    if not reply:
        raise HTTPException(status_code=400, detail="empty")
    out = await voice.speak(reply, use_cache=False)
    if not out:
        raise HTTPException(status_code=500, detail="克隆聲與通用聲都無法合成")
    return Response(content=out[0], media_type=out[1])


@app.get("/setup/family")
async def setup_get_family():
    exists, text = family.read_text()
    return {"exists": exists, "text": text}


@app.post("/setup/family")
async def setup_save_family(text: str = Form("")):
    if len(text) > 50_000:
        raise HTTPException(status_code=400, detail="內容太長了（上限五萬字）")
    d, err = family.save_text(text)
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "facts": family.count(d), "bereavement": len(d["bereavement"])}


@app.get("/setup/patterns")
async def setup_patterns():
    """「最近常說的話」：只回次數與時段，不做評分或健康判讀——那是醫師的事。"""
    now = int(time.time())
    day, week = now - 86400, now - 7 * 86400
    items = []
    for g in memory.patterns:
        wk = sum(1 for t in g["times"] if t >= week)
        if wk:
            items.append({"text": g["key"], "today": sum(1 for t in g["times"] if t >= day),
                          "week": wk, "last": max(g["times"])})
    items.sort(key=lambda x: (-x["week"], -x["last"]))
    # 一天當中哪個時段說得最多，幫家人抓陪伴的時機
    buckets = {"清晨 (0-6)": 0, "上午 (6-12)": 0, "下午 (12-18)": 0, "晚上 (18-24)": 0}
    labels = list(buckets)
    for g in memory.patterns:
        for t in g["times"]:
            if t >= week:
                buckets[labels[min(3, datetime.fromtimestamp(t).hour // 6)]] += 1
    return {"items": items[:12], "by_time": buckets, "total_week": sum(i["week"] for i in items)}


@app.get("/setup/history")
async def setup_history():
    return {"summary": memory.summary, "recent": memory.history[-30:]}


# ── 對話 ──

def _audio_response(content, media_type, text, reply):
    return Response(content=content, media_type=media_type, headers={   # header 只能是 ASCII
        "X-User-Text": urllib.parse.quote(text), "X-Reply-Text": urllib.parse.quote(reply)})


def _transcribe(audio):
    kw = {"hotwords": config.ASR_HOTWORDS} if config.ASR_HOTWORDS else {}
    segments, _ = whisper.transcribe(
        audio, beam_size=config.ASR_BEAM, language=config.ASR_LANG, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": config.ASR_MIN_SILENCE_MS},
        # 每次只有一句話，拿前文當提示反而容易一路幻聽下去
        condition_on_previous_text=False, **kw)
    return "".join(seg.text for seg in segments).strip()


def _ask_brain(text):
    msgs = [{"role": "system", "content": llm.system_prompt(memory.summary)},
            *memory.recent(), {"role": "user", "content": text}]
    reply, blocked = guards.finalize_reply(llm.chat(msgs), text)
    if blocked:
        print("⚠ 已改寫不該說出口的回覆（死訊、出門邀約、錢與密碼，或重複／斷言的句子）")
    if not reply:
        raise ValueError("大腦回了空白")
    return reply


@app.post("/interact")
async def interact(request: Request):
    if whisper is None:
        return JSONResponse({"type": "error", "reply": "我還在準備中，請等我一下下再說。"},
                            status_code=503)
    pcm = await request.body()
    if len(pcm) < 6400:   # < 0.2 秒（16kHz int16）
        return Response(status_code=204)
    pcm = pcm[:len(pcm) // 2 * 2]   # 奇數位元組會讓 frombuffer 拋錯
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    text = await run_in_threadpool(_transcribe, audio)   # 別卡住 event loop
    if not text:
        return JSONResponse({"type": "no_speech"})
    print(f"爺爺：{text}")
    memory.track_utterance(text)

    # 固定句排在長度過濾之前：單字的「痛」「餓」也要能命中
    hit = phrases.match(text)
    # 通報獨立判斷：緊急詞不能因為家人還沒錄那句音檔就漏掉
    level = guards.urgency_of(text, hit)
    if level:
        memory.fire_bg(notify.notify_family(
            f"爺爺剛說了：「{text}」（{datetime.now():%H:%M}），"
            + ("可能有人在問他錢或密碼，請確認是不是詐騙電話。" if guards.is_scam_talk(text)
               else "請留意。"), level))
    if hit:
        print(f"［固定句命中］→ {hit['text']}")
        memory.remember(text, hit["text"])
        return _audio_response(hit["audio"], hit["media"], text, hit["text"])
    if len(text) < 2:   # 沒命中固定句的單字多半是雜音
        return JSONResponse({"type": "no_speech"})

    reply = guards.fixed_reply(text)   # 找已過世的家人、疑似詐騙：固定那一句
    if reply:
        print(f"［固定回答］→ {reply}")
    else:
        try:
            reply = await run_in_threadpool(_ask_brain, text)
        except Exception as e:
            print(f"大腦錯誤：{e}")
            return JSONResponse({"type": "error", "reply": "不好意思，我現在有點問題，請稍後再說。"})
    print(f"回應：{reply}")

    # 長輩中途放棄、關掉分頁：沒聽到的這一輪不要記，免得污染下一次的上下文
    if await request.is_disconnected():
        print("平板已斷線，丟棄本輪（不寫入記憶）")
        return Response(status_code=204)
    memory.remember(text, reply)
    out = await voice.speak(reply, config.CHARACTER.get("voice_spk", ""))
    if out:
        return _audio_response(out[0], out[1], text, reply)
    return JSONResponse({"type": "text_only", "user": text, "reply": reply})


def main():
    import uvicorn
    print("=" * 50)
    print("  爺爺語音陪伴系統")
    print("=" * 50)
    try:
        print(f"  平板 Chrome 打開：http://{_local_ip()}:{config.PORT}")
    except OSError:
        pass
    print("  確保平板和電腦在同一個 WiFi")
    print("=" * 50)
    uvicorn.run(app, host="0.0.0.0", port=config.PORT, log_level="warning")
