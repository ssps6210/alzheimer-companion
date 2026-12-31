"""記憶：近期對話、長期記憶摘要、「最近常說的話」。全部存在本機檔案，不出門。"""
import asyncio
import difflib
import json
import os
import re
import time

from fastapi.concurrency import run_in_threadpool

from . import config, llm

_cfg = config.CFG["memory"]
MAX_HISTORY = _cfg["max_history"]
PERSIST = _cfg["persist"]
SUMMARY_TRIGGER = _cfg["summary_trigger"]
MEMORY_FILE = os.path.join(config.ROOT, "memory.json")

history = []
summary = ""          # 滾動長期記憶筆記（背景由 LLM 濃縮）
_summarizing = False  # 防止重疊的摘要任務
_bg_tasks = set()     # 強引用背景任務，避免被 GC 中途回收


def fire_bg(coro):
    """背景執行一個 coroutine，留住引用免得被回收。"""
    try:
        t = asyncio.create_task(coro)
        _bg_tasks.add(t)
        t.add_done_callback(_bg_tasks.discard)
    except RuntimeError:
        pass


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def load():
    """重啟不忘：讀回近期對話與長期摘要。"""
    global history, summary
    if not PERSIST or not os.path.exists(MEMORY_FILE):
        return
    try:
        d = _read_json(MEMORY_FILE)
        history = d.get("history") or []
        summary = d.get("summary") or ""
        print(f"記憶載入：近期 {len(history)} 則、摘要 {len(summary)} 字")
    except Exception as e:
        print(f"記憶載入失敗（忽略）：{e}")


def save():
    if not PERSIST:
        return
    try:
        _write_json(MEMORY_FILE, {"history": history, "summary": summary})
    except Exception as e:
        print(f"記憶儲存失敗（忽略）：{e}")


def recent():
    return history[-MAX_HISTORY:]


def remember(user_text, reply_text):
    """記一輪對話；太長時把較舊的摺進長期摘要（背景，不擋回覆）。"""
    history.append({"role": "user", "content": user_text})
    if reply_text:
        history.append({"role": "assistant", "content": reply_text})
    if SUMMARY_TRIGGER and len(history) > SUMMARY_TRIGGER and not _summarizing:
        fold = list(history[:-MAX_HISTORY])
        del history[:-MAX_HISTORY]
        fire_bg(_fold_and_summarize(fold))
    save()


def _transcript(msgs, me="我"):
    return "\n".join(f"{'爺爺' if m['role'] == 'user' else me}：{m['content']}" for m in msgs)


async def _fold_and_summarize(fold_msgs):
    """把較舊的對話濃縮成長期筆記。背景、盡力而為，失敗就算了。"""
    global summary, _summarizing
    _summarizing = True
    try:
        prompt = ("把對話濃縮成一段給陪伴AI的長期記憶筆記（150字內）："
                  "記住關於爺爺的穩定事實、他關心的事、提到的人，用簡短短句，不要流水帳。\n\n"
                  f"目前筆記：{summary or '（無）'}\n\n新對話：\n{_transcript(fold_msgs)}\n\n更新後的筆記：")
        new = await run_in_threadpool(
            llm.chat, [{"role": "user", "content": prompt}], 0.3, 220)
        if new:
            summary = new[:600]
            save()
            print(f"［長期記憶更新］{summary[:40]}…")
    except Exception as e:
        print(f"記憶摘要失敗（忽略）：{e}")
    finally:
        _summarizing = False


async def daily_summary_text():
    """給家人的當日關懷摘要（100 字內）。"""
    if not history and not summary:
        return ""
    prompt = ("根據以下今天的對話與長期記憶，寫一段給家人的簡短關懷摘要（100字內）："
              "爺爺今天聊了什麼、心情如何、有沒有需要注意的（不適/情緒/重複擔心的事）。"
              "用平實中文，不要客套。\n\n"
              f"長期記憶：{summary or '（無）'}\n\n今天對話：\n{_transcript(history[-20:], '陪伴')}\n\n摘要：")
    return await run_in_threadpool(llm.chat, [{"role": "user", "content": prompt}], 0.4, 200)


# ── 「最近常說的話」：幫家人看見長輩在意什麼 ──
# 刻意的界線：這是陪伴觀察，不是醫療判讀。只呈現「他最近常提到什麼」，不做退化評分。
# 另外存一份的原因：history 只留最近幾則、其餘摺進摘要，算不出趨勢。
PATTERNS_FILE = os.path.join(config.ROOT, "patterns.json")
PATTERN_KEEP_DAYS = 14
PATTERN_MAX_GROUPS = 200
_SIMILAR_ENOUGH = 0.65   # 「我要回家」「我想回家了」要能歸成同一件事（實測 0.667）
patterns = []            # [{"key": str, "times": [unix_ts, ...]}]


def _norm(s):
    """去掉標點與空白，讓「現在幾點？」和「現在幾點」算同一句。"""
    return re.sub(r"[\s，。？！、,.?!~…；;：:「」『』（）()]", "", s or "")


def load_patterns():
    global patterns
    try:
        patterns = _read_json(PATTERNS_FILE).get("groups", []) if os.path.exists(PATTERNS_FILE) else []
    except Exception as e:
        print(f"常說的話載入失敗（忽略）：{e}")
        patterns = []


def track_utterance(text, now=None):
    """記一次長輩說的話，歸到相近的一組。失敗一律吞掉——附加功能不能影響對話。"""
    try:
        key = _norm(text)
        if len(key) < 2:
            return
        ts = int(now or time.time())
        best = max(patterns, key=lambda g: difflib.SequenceMatcher(None, key, g["key"]).ratio(),
                   default=None)
        if best and difflib.SequenceMatcher(None, key, best["key"]).ratio() >= _SIMILAR_ENOUGH:
            best["times"].append(ts)
        else:
            patterns.append({"key": key, "times": [ts]})
        cutoff = ts - PATTERN_KEEP_DAYS * 86400
        for g in patterns:
            g["times"] = [t for t in g["times"] if t >= cutoff]
        patterns[:] = [g for g in patterns if g["times"]]
        if len(patterns) > PATTERN_MAX_GROUPS:   # 留最常出現的
            patterns.sort(key=lambda g: len(g["times"]), reverse=True)
            del patterns[PATTERN_MAX_GROUPS:]
        _write_json(PATTERNS_FILE, {"groups": patterns})
    except Exception as e:
        print(f"常說的話記錄失敗（忽略）：{e}")


def last_heard_ts():
    """長輩最後一次說話的時間（unix 秒），從會存檔的「常說的話」取；沒有紀錄回 None。"""
    times = [t for g in patterns for t in g.get("times", [])]
    return max(times) if times else None
