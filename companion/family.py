"""家庭事實表 family.yaml：家人寫下的「真的事實」與審定過的喪親回答。

為什麼不讓模型自己記：4B 的小模型記錯、編造的機率不低，而它說錯一個人名、
一個地方，長輩會拿去對照現實、更混亂。家人寫下來的才是真的，也才測得了。
檔案不入庫（含家人隱私），範本見 family.example.yaml，家人管理台也能直接編輯。
"""
import os

import yaml

from .config import LANG, ROOT

FILE = os.path.join(ROOT, "family.yaml")
EXAMPLE = os.path.join(ROOT, "family.example.yaml")
# 分類照 Memodi 的做法：人、東西放哪、作息、生命故事、近期的事、讓他安心的事
SECTIONS = ("people", "belongings", "routine", "life_story", "upcoming", "comfort")
LABELS = LANG.get("family_labels") or {}
INTRO = LANG.get("family_intro") or ""

facts = {}


def parse(text):
    """解析並檢查 family.yaml。回 (dict, 錯誤訊息或 None)。"""
    try:
        d = yaml.safe_load(text or "") or {}
    except Exception as e:
        return {}, f"格式有誤（YAML）：{e}"
    if not isinstance(d, dict):
        return {}, "最外層要是「分類: 內容」的格式"
    out = {}
    for key in SECTIONS:
        items = d.get(key) or []
        if not isinstance(items, list) or not all(isinstance(x, (str, int, float)) for x in items):
            return {}, f"「{key}」底下要是一行一項的清單（每行以 - 開頭）"
        out[key] = [str(x).strip() for x in items if str(x).strip()]
    bereavement = []
    for i, b in enumerate(d.get("bereavement") or [], 1):
        if not isinstance(b, dict):
            return {}, f"bereavement 第 {i} 項格式不對"
        triggers = [str(t).strip() for t in (b.get("triggers") or []) if str(t).strip()]
        reply = str(b.get("reply") or "").strip()
        if not triggers or not reply:
            return {}, f"bereavement 第 {i} 項要有 triggers（怎麼稱呼這個人）和 reply（固定的回答）"
        if not b.get("approved_by"):
            return {}, f"bereavement 第 {i} 項要寫 approved_by：是哪位家人決定這樣回答的"
        bereavement.append({"about": str(b.get("about") or triggers[0]), "triggers": triggers,
                            "reply": reply, "approved_by": str(b["approved_by"]),
                            "approved_on": str(b.get("approved_on") or "")})
    out["bereavement"] = bereavement
    return out, None


def count(d):
    return sum(len(d.get(k, [])) for k in SECTIONS)


def load():
    global facts
    facts = {}
    if not os.path.exists(FILE):
        return
    with open(FILE, encoding="utf-8") as f:
        d, err = parse(f.read())
    if err:
        print(f"⚠ family.yaml 讀取失敗（先不用）：{err}")
        return
    facts = d
    print(f"家庭事實表：{count(d)} 條事實、{len(d['bereavement'])} 則喪親固定回答")


def read_text():
    """家人管理台要顯示的原文；還沒有就給範本。回 (是否已存在, 內容)。"""
    exists = os.path.exists(FILE)
    src = FILE if exists else EXAMPLE
    if not os.path.exists(src):
        return exists, ""
    with open(src, encoding="utf-8") as f:
        return exists, f.read()


def save_text(text):
    """檢查通過才寫檔並重新載入。回 (dict, 錯誤訊息或 None)。"""
    d, err = parse(text)
    if err:
        return d, err
    with open(FILE, "w", encoding="utf-8") as f:
        f.write(text)
    load()
    return d, None


def prompt():
    lines = [f"【{LABELS.get(k, k)}】" + "；".join(facts[k]) for k in SECTIONS if facts.get(k)]
    return ("\n\n（" + INTRO + "）：\n" + "\n".join(lines)) if lines else ""
