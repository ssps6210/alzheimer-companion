"""大腦：選本機或雲端、組系統提示詞、送出請求。所有呼叫 LLM 的地方都走 chat()。"""
import os
from datetime import datetime

import requests

from . import config, family

_cfg = config.CFG["llm"]


def _resolve():
    """決定這次用哪個大腦。回 (base_url, model, api_key, 是否本機)。

    本機優先的理由不只是省一把金鑰：本機模型跑起來，對話文字完全不出門。
    雲端只是備援，而且要使用者自己填金鑰。"""
    base, model = _cfg["base_url"], _cfg["model"]
    key = os.environ.get(_cfg["api_key_env"], "") if _cfg.get("api_key_env") else ""
    is_local = "localhost" in base or "127.0.0.1" in base
    if not is_local:
        print(f"大腦：雲端 {model}（對話文字會送到 {base.split('//')[-1].split('/')[0]}）")
        return base, model, key, False
    if model == "qwen3:4b":
        # Ollama 的 qwen3:4b 指向只會思考的版本：關不掉推理，回覆整句是空的（實測）
        print("⚠ llm.model 是 qwen3:4b，這個版本只會思考、回覆會是空的。\n"
              "  請改成 qwen3:4b-instruct，並 `ollama pull qwen3:4b-instruct`")
    try:   # 本機模型有在跑嗎？
        requests.get(base.rstrip("/").rsplit("/v1", 1)[0] + "/api/tags", timeout=2)
        print(f"大腦：本機模型 {model}（對話文字不出這台電腦）")
        return base, model, key, True
    except Exception:
        pass
    fb, fb_env = _cfg.get("fallback_base_url"), _cfg.get("fallback_api_key_env") or ""
    fb_key = os.environ.get(fb_env, "") if fb_env else ""
    if fb and fb_key:
        print(f"大腦：本機模型連不上 → 改用雲端備援 {_cfg.get('fallback_model')}（對話文字會送到雲端）")
        return fb, _cfg.get("fallback_model"), fb_key, False
    print(f"⚠ 大腦連不上：本機模型（{base}）沒在跑，也沒設定雲端備援金鑰。\n"
          f"  兩條路擇一：① 裝 Ollama 並 `ollama pull {model}`（本機、免金鑰、最私密）\n"
          f"            ② 在 .env 填 {fb_env or 'NVIDIA_API_KEY'}（雲端、較聰明）")
    return base, model, key, True


BASE_URL, MODEL, API_KEY, IS_LOCAL = _resolve()
TEMPERATURE = _cfg["temperature"]
MAX_TOKENS = _cfg["max_tokens"]
TIMEOUT = _cfg["timeout"]
KEY_ENV = _cfg.get("fallback_api_key_env") or ""


def no_think(body):
    """把「關掉思考」需要的欄位補進請求。推理開著的話，內心獨白會被截斷後漏進回覆。"""
    if _cfg["disable_thinking"]:
        body["chat_template_kwargs"] = {"enable_thinking": False}
        # 有些模型不吃上面那個（實測 Ollama 上的 qwen3.5:9b），只認 reasoning_effort
        if _cfg.get("reasoning_effort"):
            body["reasoning_effort"] = _cfg["reasoning_effort"]
    return body


def request_body(messages, temperature=None, max_tokens=None):
    return no_think({"model": MODEL, "messages": messages, "stream": False,
                     "temperature": TEMPERATURE if temperature is None else temperature,
                     "max_tokens": MAX_TOKENS if max_tokens is None else max_tokens})


def post(body, timeout=None):
    """送出請求，回 requests.Response（呼叫端自己決定怎麼處理錯誤碼）。"""
    return requests.post(f"{BASE_URL}/chat/completions", json=body,
                         headers={"Authorization": f"Bearer {API_KEY}"} if API_KEY else {},
                         timeout=TIMEOUT if timeout is None else timeout)


def content_of(r):
    r.raise_for_status()
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


def chat(messages, temperature=None, max_tokens=None, timeout=None):
    """同步呼叫（請放在 run_in_threadpool 裡）。回模型的文字。"""
    return content_of(post(request_body(messages, temperature, max_tokens), timeout))


WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def system_prompt(summary=""):
    """人設 + 現在的日期時間 + 長期記憶摘要 + 家庭事實表。"""
    now = datetime.now()
    hour = now.hour
    # 0-4 點要講「凌晨」不是「下午」（失智長者半夜常問時間，不能餵錯給模型）
    tod = ("凌晨" if hour < 5 else "早上" if hour < 12 else
           "中午" if hour == 12 else "下午" if hour < 18 else "晚上")
    date_line = (f"今天是{now.year}年{now.month}月{now.day}日"
                 f"{WEEKDAYS[now.weekday()]}，現在是{tod}{hour % 12 or 12}點。")
    prompt = config.CHARACTER["persona"].replace("{date_line}", date_line)
    if summary:
        prompt += ("\n\n（以下是你對爺爺的長期記憶，自然地融入關心即可；"
                   "不要主動提起他說過的話、也不要考他記不記得）：\n" + summary)
    return prompt + family.prompt()
