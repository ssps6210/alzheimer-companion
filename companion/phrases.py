"""固定句：家人親口錄好的常用回答（「該吃藥囉」），命中就直接播，不經過大腦和克隆聲。"""
import json
import os

from .config import ROOT
from .guards import mentions

DIR = os.path.join(ROOT, "phrases")
CONFIG = os.path.join(DIR, "phrases.json")
PHRASES = []   # [{triggers, audio, media, text, alert}]


def media_type(path):
    return "audio/mpeg" if path.lower().endswith(".mp3") else "audio/wav"


def _alert_level(v):
    """alert 欄位 → 'urgent'（出聲）/ 'notice'（靜音）/ None。舊格式 true 視為 notice。"""
    if v is True:
        return "notice"
    if isinstance(v, str) and v.lower() in ("urgent", "notice"):
        return v.lower()
    return None


def rules():
    """phrases.json 的原始規則（家人管理台用）。"""
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def load():
    PHRASES.clear()
    if not os.path.exists(CONFIG):
        print(f"（無固定句設定 {CONFIG}，跳過快取層）")
        return
    for rule in rules():
        f = os.path.join(DIR, rule.get("file", ""))
        if not rule.get("triggers") or not os.path.isfile(f):
            print(f"⚠ 固定句略過（缺 triggers 或音檔不存在）：{rule.get('file')}")
            continue
        with open(f, "rb") as fh:
            PHRASES.append({"triggers": rule["triggers"], "audio": fh.read(),
                            "media": media_type(f), "text": rule.get("text", ""),
                            "alert": _alert_level(rule.get("alert"))})
    print(f"固定句快取：載入 {len(PHRASES)} 條")


def match(text):
    """第一條「有提到、且沒被否定」的規則勝出（「不痛」不會播「哪裡痛？」）。"""
    for p in PHRASES:
        if mentions(text, p["triggers"]):
            return p
    return None
