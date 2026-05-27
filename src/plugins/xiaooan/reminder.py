
"""
小安定时提醒 v1.0
=================
自然语言设置提醒，到点主动通知。

触发：
  「30分钟后提醒我开会」
  「明天9点叫我起床」
  「每天8点提醒我背单词」
  「下周三下午3点提醒我交报告」

存储：memory_data/reminders.json
"""

import os
import re
import json
import time
import threading
from datetime import datetime, timedelta
from typing import Optional, List, Dict

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("reminder")

REMINDER_FILE = os.path.join("memory_data", "reminders.json")
_lock = threading.RLock()


def _load() -> list:
    if os.path.exists(REMINDER_FILE):
        try:
            with open(REMINDER_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def _save(reminders: list):
    tmp = REMINDER_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(reminders, f, ensure_ascii=False, indent=2)
        os.replace(tmp, REMINDER_FILE)
    except Exception as e:
        log.warning(f"[提醒] 写入失败: {e}")


# ── 时间解析 ──

_MINUTES_RE = re.compile(r'(\d+)\s*(?:分钟|分|min)', re.IGNORECASE)
_HOURS_RE = re.compile(r'(\d+)\s*(?:小时|钟头|h)', re.IGNORECASE)
_TOMORROW_RE = re.compile(r'明天|次日', re.IGNORECASE)
_AFTERNOON_RE = re.compile(r'(?:下午|午后|pm)', re.IGNORECASE)
_MORNING_RE = re.compile(r'(?:早上|上午|早晨|am)', re.IGNORECASE)
_EVENING_RE = re.compile(r'(?:晚上|傍晚|pm)', re.IGNORECASE)
_DAILY_RE = re.compile(r'每天|每日|每天早上|每天晚上|每早|每晚', re.IGNORECASE)
_WEEKDAY_RE = re.compile(r'(?:下周?)([一二三四五六日天])', re.IGNORECASE)
_TIME_RE = re.compile(r'(\d{1,2})[点:：](\d{0,2})', re.IGNORECASE)

_WEEKDAY_MAP = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def parse_reminder_time(text: str) -> Optional[dict]:
    """
    解析含有提醒意图的文本，返回 {target_ts, repeat, label} 或 None。
    repeat: None(单次) / "daily" / 星期数字
    """
    now = datetime.now()
    target = None
    repeat = None
    label = text

    # ── 相对分钟 ──
    mm = _MINUTES_RE.search(text)
    hh = _HOURS_RE.search(text)
    if mm or hh:
        delta = timedelta()
        if hh:
            delta += timedelta(hours=int(hh.group(1)))
        if mm:
            delta += timedelta(minutes=int(mm.group(1)))
        target = now + delta
        return {"target": target, "repeat": None, "label": label}

    # ── 每天重复 ──
    daily_m = _DAILY_RE.search(text)
    if daily_m:
        repeat = "daily"
        # 提取时间
        t = _TIME_RE.search(text)
        if t:
            hour = int(t.group(1))
            minute = int(t.group(2)) if t.group(2) else 0
        elif _MORNING_RE.search(text):
            hour, minute = 8, 0
        elif _EVENING_RE.search(text):
            hour, minute = 21, 0
        else:
            hour, minute = 9, 0  # 默认9点
        try:
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
        except ValueError:
            target = now.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return {"target": target, "repeat": repeat, "label": label}

    # ── 明天 + 时间 ──
    if _TOMORROW_RE.search(text):
        t = _TIME_RE.search(text)
        if t:
            hour, minute = int(t.group(1)), int(t.group(2)) if t.group(2) else 0
            if _AFTERNOON_RE.search(text) and hour < 12:
                hour += 12
            if _EVENING_RE.search(text) and hour < 18:
                hour += 12
        elif _AFTERNOON_RE.search(text):
            hour, minute = 15, 0
        elif _MORNING_RE.search(text):
            hour, minute = 9, 0
        elif _EVENING_RE.search(text):
            hour, minute = 20, 0
        else:
            hour, minute = 9, 0
        try:
            target = (now + timedelta(days=1)).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
        except ValueError:
            target = (now + timedelta(days=1)).replace(
                hour=9, minute=0, second=0, microsecond=0
            )
        return {"target": target, "repeat": None, "label": label}

    # ── 下周X ──
    wd = _WEEKDAY_RE.search(text)
    if wd:
        day_num = _WEEKDAY_MAP.get(wd.group(1), 0)
        days_until = (day_num - now.weekday()) % 7
        if days_until == 0:
            days_until = 7  # 下周，不是今天
        t = _TIME_RE.search(text)
        hour, minute = 9, 0
        if t:
            hour, minute = int(t.group(1)), int(t.group(2)) if t.group(2) else 0
        try:
            target = (now + timedelta(days=days_until)).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
        except ValueError:
            target = (now + timedelta(days=days_until)).replace(
                hour=9, minute=0, second=0, microsecond=0
            )
        return {"target": target, "repeat": None, "label": label}

    # ── 纯时间（今天）──
    t = _TIME_RE.search(text)
    if t:
        hour = int(t.group(1))
        minute = int(t.group(2)) if t.group(2) else 0
        if _AFTERNOON_RE.search(text) and hour < 12:
            hour += 12
        if _EVENING_RE.search(text) and hour < 18:
            hour += 12
        try:
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
        except ValueError:
            target = now.replace(hour=9, minute=0, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
        return {"target": target, "repeat": None, "label": label}

    return None


# ── 意图检测 ──

_REMIND_TRIGGERS = re.compile(
    r'(?:提醒我|叫我|喊我|记得提醒|别忘了|设个?提醒|'
    r'闹钟|定时|定个?时|过.*分钟.*提醒|'
    r'(?:明天|后天|下周|每天|每日|每天).*提醒)',
    re.IGNORECASE,
)

_LIST_REMINDERS = re.compile(
    r'(?:我的提醒|查看提醒|还有什么提醒|未完成的提醒|所有提醒)',
    re.IGNORECASE,
)

_DEL_REMINDER = re.compile(
    r'(?:删除提醒|取消提醒|去掉提醒|移除提醒)',
    re.IGNORECASE,
)


def detect_reminder_intent(text: str) -> Optional[str]:
    """检测是否为提醒意图。返回提取后的提醒文本或 None。"""
    if _REMIND_TRIGGERS.search(text):
        # 去掉触发词，取后面内容
        cleaned = _REMIND_TRIGGERS.sub('', text).strip().lstrip('：:，, ').strip()
        return cleaned or text
    return None


def is_list_reminders(text: str) -> bool:
    return bool(_LIST_REMINDERS.search(text))


def is_delete_reminder(text: str) -> bool:
    return bool(_DEL_REMINDER.search(text))


# ── CRUD ──

def add_reminder(uid: int, content: str, target_ts: float,
                 repeat: Optional[str] = None) -> dict:
    """添加提醒。"""
    with _lock:
        reminders = _load()
        r = {
            "id": f"rem_{int(time.time() * 1000)}",
            "uid": uid,
            "content": content[:200],
            "target_ts": target_ts,
            "repeat": repeat,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "fired": False,
        }
        reminders.append(r)
        _save(reminders)
        log.info(f"[提醒] uid={uid} target={datetime.fromtimestamp(target_ts).strftime('%m-%d %H:%M')} {content[:40]}")
        return r


def get_user_reminders(uid: int) -> List[dict]:
    """获取用户所有未触发的提醒。"""
    now = time.time()
    reminders = _load()
    return [
        r for r in reminders
        if r.get("uid") == uid and not r.get("fired")
        and r.get("target_ts", 0) > now
    ]


def delete_reminder(uid: int, keyword: str = "") -> int:
    """删除提醒。keyword 为空则删用户最近一条。"""
    with _lock:
        reminders = _load()
        user_reminders = [r for r in reminders if r.get("uid") == uid and not r.get("fired")]
        if not user_reminders:
            return 0

        before = len(reminders)
        if keyword:
            reminders = [r for r in reminders
                         if not (r.get("uid") == uid and keyword in r.get("content", ""))]
        else:
            # 删最近创建的一条
            user_reminders.sort(key=lambda x: x.get("created_at", ""), reverse=True)
            target_id = user_reminders[0]["id"]
            reminders = [r for r in reminders if r.get("id") != target_id]

        removed = before - len(reminders)
        if removed:
            _save(reminders)
        return removed


def check_and_fire(uid: int) -> List[dict]:
    """检查并返回需要触发的提醒，同时标记为已触发（单次）或更新下次时间（重复）。"""
    now = time.time()
    with _lock:
        reminders = _load()
        to_fire = []
        updated = False

        for r in reminders:
            if r.get("uid") != uid:
                continue
            if r.get("fired"):
                continue
            if r.get("target_ts", 0) <= now:
                to_fire.append(r)
                if r.get("repeat") == "daily":
                    # 重复提醒：推到明天同一时间
                    r["target_ts"] += 86400
                    updated = True
                else:
                    r["fired"] = True
                    updated = True

        if updated:
            _save(reminders)

        return to_fire


def format_reminders(uid: int) -> str:
    """格式化用户的所有提醒。"""
    reminders = get_user_reminders(uid)
    if not reminders:
        return "你还没有设置提醒~"
    lines = ["你的提醒："]
    for i, r in enumerate(sorted(reminders, key=lambda x: x["target_ts"])[:10]):
        ts = datetime.fromtimestamp(r["target_ts"]).strftime("%m月%d日 %H:%M")
        rep = " [每天]" if r.get("repeat") == "daily" else ""
        lines.append(f"  {i+1}. {ts}{rep} — {r['content'][:60]}")
    return "\n".join(lines)
