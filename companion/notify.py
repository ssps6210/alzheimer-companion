"""通知家人：Telegram、LINE（有設哪個就發哪個），每日摘要、整天沒說話的提醒。

分級：只有 urgent（跌倒／胸口／救命）讓家人手機響，其餘靜音送達。每件小事都響，
家人最後會關掉通知，真正緊急時也傳不到。
"""
import asyncio
import os
from datetime import datetime, timedelta

import requests
from fastapi.concurrency import run_in_threadpool

from . import config, memory

_cfg = config.CFG["notify"]
TELEGRAM_TOKEN = os.environ.get(_cfg["telegram_token_env"], "")
TELEGRAM_CHAT = os.environ.get(_cfg["telegram_chat_env"], "")
# LINE Notify 已在 2025-03-31 停止，這裡用的是 LINE 官方帳號的 Messaging API
LINE_TOKEN = os.environ.get(_cfg["line_token_env"], "")
LINE_TO = os.environ.get(_cfg["line_to_env"], "")
DAILY_SUMMARY_HOUR = _cfg["daily_summary_hour"]
INACTIVITY_HOUR = _cfg["inactivity_alert_hour"]


def configured():
    return bool(TELEGRAM_TOKEN and TELEGRAM_CHAT) or bool(LINE_TOKEN and LINE_TO)


async def notify_family(text, level="notice"):
    """盡力而為；沒設定就什麼都不做。"""
    urgent = level == "urgent"
    msg = ("🚨【緊急】" if urgent else "⚠️【留意】") + text
    sent = []
    if TELEGRAM_TOKEN and TELEGRAM_CHAT:
        body = {"chat_id": TELEGRAM_CHAT, "text": msg, "disable_notification": not urgent}
        try:
            await run_in_threadpool(lambda: requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=body, timeout=10))
            sent.append("Telegram")
        except Exception as e:
            print(f"Telegram 通知失敗（忽略）：{e}")
    if LINE_TOKEN and LINE_TO:
        # 免費方案每月推播則數有限：每日摘要與留意通知會吃額度
        body = {"to": LINE_TO, "messages": [{"type": "text", "text": msg[:5000]}],
                "notificationDisabled": not urgent}
        try:
            r = await run_in_threadpool(lambda: requests.post(
                "https://api.line.me/v2/bot/message/push", json=body, timeout=10,
                headers={"Authorization": f"Bearer {LINE_TOKEN}"}))
            if r.status_code == 200:
                sent.append("LINE")
            else:   # 429 = 本月額度用完；401 = 權杖錯
                print(f"LINE 通知失敗（{r.status_code}）：{r.text[:120]}")
        except Exception as e:
            print(f"LINE 通知失敗（忽略）：{e}")
    if sent:
        print(f"［已通知家人／{level}／{'+'.join(sent)}］{text[:40]}")


async def _every_day_at(hour, job):
    if hour is None or hour < 0:
        return
    while True:
        now = datetime.now()
        target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            await job()
        except Exception as e:
            print(f"每日排程失敗（忽略）：{e}")


async def _send_daily_summary():
    s = await memory.daily_summary_text()
    if s:
        await notify_family(f"📋 爺爺今日摘要（{datetime.now():%m/%d}）\n{s}")


async def _check_inactivity():
    """長輩今天還沒說過話，就靜音通知家人（可能出門、睡了，也可能不舒服或平板沒電）。"""
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    last = memory.last_heard_ts()
    if last is None or last < midnight.timestamp():
        await notify_family(f"爺爺今天到 {INACTIVITY_HOUR} 點都還沒跟小幫手說過話，"
                            f"有空請打個電話或看一下他（也可能只是出門或平板沒電）。")


def start_schedules():
    memory.fire_bg(_every_day_at(DAILY_SUMMARY_HOUR, _send_daily_summary))
    memory.fire_bg(_every_day_at(INACTIVITY_HOUR, _check_inactivity))
