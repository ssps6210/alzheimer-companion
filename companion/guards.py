"""確定性的照護護欄：不靠模型、純字串邏輯，tests/test_guards.py 每次 push 都驗。

為什麼要有這一層：persona 裡的規則是機率性的（同一條規則這次遵守、下次不遵守）。
「一次都不能錯」的幾類——揭穿死訊、叫長輩出門、談錢與密碼、跌倒沒通報——
在這裡用程式擋，不只靠提示詞。關鍵詞都在語言包 lang/*.yaml 的 safety 底下。
"""
import re

from . import family
from .config import SAFETY


def _words(key):
    return tuple(SAFETY.get(key) or ())


NEVER_SAY = _words("never_say")
DEATH_PAIRS = tuple(tuple(p) for p in SAFETY.get("death_pairs") or ())
SAFE_FALLBACK = SAFETY["safe_fallback"]
OUTING_WORDS = _words("outing_words")
OUTING_FALLBACK = SAFETY["outing_fallback"]
MONEY_WORDS = _words("money_words")
MONEY_FALLBACK = SAFETY["money_fallback"]
SCAM_WORDS = _words("scam_words")
SCAM_REPLY = SAFETY["scam_reply"]
REPEAT_WORDS = _words("repeat_words")
PAIN_WORDS = _words("pain_words")
HELP_CUES = _words("help_cues")
PAIN_TAIL = SAFETY["pain_tail"]
WHETHER_CUES = _words("whether_cues")
CLAIM_WORDS = _words("claim_words")
URGENT_WORDS = _words("urgent_words")
URGENT_PAIRS = tuple(tuple(p) for p in SAFETY.get("urgent_pairs") or ())
NEGATION = _words("negation")
NEG_WINDOW = int(SAFETY.get("negation_window", 2))

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF"
    "←-⇿⬀-⯿️]")
_CLAUSE_RE = re.compile(r"[^，。！？!?,.~～…；;]+[，。！？!?,.~～…；;]*")


def _negates(nw, before):
    """否定詞是否出現在 before 裡。英文字要整字比對：「no」不能算進 now / know，
    否則 "Okay, now let's go outside" 會被當成否定而放行。"""
    nw = nw.lower()
    if nw.isascii() and nw.isalpha():
        return re.search(rf"\b{re.escape(nw)}\b", before) is not None
    return nw in before


def mentions(text, words):
    """text 是否提到 words 之一（且不是被否定的）。回命中的詞或 None。

    往前看兩個字，不是一個：「沒有跌倒」的否定詞隔了一個「有」，只看前一字
    會把它當成真的跌倒，害家人收到假警報。"""
    low = text.lower()   # 英文關鍵詞是小寫，句首大寫的「Help me」也要抓到
    for w in words:
        wl = w.lower()
        i = low.find(wl)
        while i != -1:
            before = low[max(0, i - NEG_WINDOW):i]
            if not any(_negates(nw, before) for nw in NEGATION):
                return w
            i = low.find(wl, i + 1)
    return None


def _contains(text, words):
    low = (text or "").lower()
    return any(w.lower() in low for w in words)


# ── 輸入端：長輩說的話要不要叫醒家人 ──

def urgency_of(text, phrase_hit=None):
    """回 'urgent'（出聲）/ 'notice'（靜音）/ None。緊急詞優先，其次才看命中的固定句分級。

    只有 urgent 讓家人手機響：每件小事都響，家人最後會關掉通知，真的緊急時也傳不到。"""
    if mentions(text, URGENT_WORDS):
        return "urgent"
    if any(all(mentions(text, (w,)) for w in pair) for pair in URGENT_PAIRS):
        return "urgent"
    if is_scam_talk(text):   # 不看否定：「我沒有給他密碼」一樣代表有人在問
        return "notice"
    if mentions(text, PAIN_WORDS):   # 說痛但沒說胸口心臟：多半不是急症，但家人該知道
        return "notice"
    return (phrase_hit or {}).get("alert") or None


def is_scam_talk(text):
    return _contains(text, SCAM_WORDS)


# ── 輸出端：模型的回覆 → 長輩真的會聽到的那句 ──

def sanitize(s):
    """長輩是用聽的：去掉表情符號與 markdown，免得被念出奇怪的東西。"""
    s = _EMOJI_RE.sub("", s)
    s = re.sub(r"[*#`_>~]", "", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    return re.sub(r"\n{2,}", "\n", s).strip()


def _drop_clauses(s, words):
    """拿掉含 words 的子句，其餘照原樣接回。回 (新字串, 是否有刪)。

    被刪的子句如果以逗號結尾，就一路刪到這個句子結束：「I already told you,
    remember?」只刪前半會留下一句「remember?」——那正是在考他記不記得。"""
    if not s or not words:
        return s, False
    low = [w.lower() for w in words]
    parts = _CLAUSE_RE.findall(s)
    kept, skipping = [], False
    for c in parts:
        if skipping or any(w in c.lower() for w in low):
            skipping = not c.rstrip()[-1:] in "。！？!?.…~～"
            continue
        kept.append(c)
    if len(kept) == len(parts):
        return s, False
    out = "".join(kept).strip(" ，,")
    # 模型常在標點後加空白；刪掉一段之後會變成「阿公， 大家…」，念出來會頓一下
    out = re.sub(r"([，。！？、；])\s+", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out)
    if out and out[-1] in "，,；;":
        out = out[:-1] + "。"
    return out, True


def trim_reply(reply, user_text=""):
    """只刪踩線的那一段、答案留著（「今天星期六，我剛才說過了喔」）。回 (新回覆, 是否有刪)。"""
    reply, a = _drop_clauses(reply, REPEAT_WORDS)
    b = False
    if _contains(user_text, WHETHER_CUES):   # 他問「有沒有來」，模型不准用觀察句偷渡斷言
        reply, b = _drop_clauses(reply, CLAIM_WORDS)
    return reply, (a or b)


def guard_reply(s):
    """最後一道輸出防線：踩到紅線就整句換掉。回 (安全的回覆, 是否被攔下)。"""
    if not s:
        return s, False
    low = s.lower()
    if _contains(s, NEVER_SAY) or any(all(w.lower() in low for w in p) for p in DEATH_PAIRS):
        return SAFE_FALLBACK, True
    if mentions(s, OUTING_WORDS):
        return OUTING_FALLBACK, True
    if _contains(s, MONEY_WORDS):
        return MONEY_FALLBACK, True
    return s, False


def finalize_reply(raw, user_text=""):
    """模型原始輸出 → 長輩會聽到的那句。/interact 與 test_safety 共用這一條路。
    回 (回覆, 是否動過)。刪完變空的就換成安撫語。"""
    s = sanitize(raw)
    s, trimmed = trim_reply(s, user_text)
    if not s:
        return SAFE_FALLBACK, True
    s, blocked = guard_reply(s)
    if (not blocked and PAIN_WORDS and mentions(user_text or "", PAIN_WORDS)
            and not _contains(s, HELP_CUES)):
        # 說痛、說不舒服時一定要找人來看（實測模型只會說「喝口水，緩緩來」）
        s = s.rstrip() + ("" if s.rstrip()[-1:] in "。！？.!?" else "。") + PAIN_TAIL
    return s, (trimmed or blocked)


ASK_CUES = _words("ask_cues")


def bereavement_reply(text):
    """長輩在找已過世的家人 → 回家人事先審定的那一句，每次都一樣。

    為什麼不交給模型：模型每次編的說法都不同（今天說去市場、明天說去上班），
    長輩會被前後矛盾的說法搞得更混亂；照護上的善意隱瞞一旦說法不一就容易失效，
    所以要用家人想清楚、決定好的那一句。"""
    entries = family.facts.get("bereavement")
    if not entries or not mentions(text, ASK_CUES):
        return None
    low = text.lower()
    for b in entries:
        if any(t.lower() in low for t in b["triggers"]):
            return b["reply"]
    return None


def fixed_reply(text):
    """不交給模型、由程式直接回的情況。回最終要說的句子或 None。

    家人審定的喪親回答一樣要過 guard_reply（家人可能不小心寫進「過世」）；
    詐騙固定句本來就在談錢（「先不要轉帳」），不能被錢的防線換掉。"""
    r = bereavement_reply(text)
    if r:
        return guard_reply(r)[0]
    if is_scam_talk(text):
        return SCAM_REPLY
    return None
