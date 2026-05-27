"""
小安多轮意图追踪 v1.0
====================
轻量 per-user state machine，追踪需要多轮交互的任务。

支持意图：
  - search: 用户要查东西 → 等确认搜索关键词
  - remind: 用户要设置提醒 → 等时间+内容
  - tell_story: 用户要听故事 → 等确认主题
  - recommend: 用户要推荐 → 等了解偏好
"""

import re
import time
from typing import Optional, Dict, Any

from .logger import log
from .state import pending_intents, MAX_INTENT_TURNS, INTENT_TTL

# ── 意图识别模式 ──

_INTENT_PATTERNS = {
    "search": re.compile(
        r'(帮我查|查一下|搜一下|帮我搜|搜索|帮我看看|'
        r'帮我找|找一下|有没有.*的)',
        re.IGNORECASE,
    ),
    "remind": re.compile(
        r'(提醒我|记得提醒|别忘了|设个闹钟|到.*叫我|'
        r'(?:明天|后天|下周|等会|过.*分钟).*提醒)',
        re.IGNORECASE,
    ),
    "tell_story": re.compile(
        r'(讲故事|讲个故事|说个故事|来段故事|睡前故事)',
        re.IGNORECASE,
    ),
    "recommend": re.compile(
        r'(推荐|推荐一下|有什么(?:好|值得).*的|帮我推荐)',
        re.IGNORECASE,
    ),
}


def detect_intent(text: str) -> Optional[Dict[str, Any]]:
    """从用户消息检测是否存在需要多轮追踪的意图。"""
    if not text:
        return None

    for intent_type, pattern in _INTENT_PATTERNS.items():
        m = pattern.search(text)
        if m:
            return {
                "intent": intent_type,
                "trigger": m.group(0),
                "slots": {},
                "turns": 0,
                "created_at": time.time(),
            }

    return None


def check_pending_intent(uid: int) -> Optional[Dict[str, Any]]:
    """检查用户是否有未完成的意图。"""
    intent = pending_intents.get(uid)
    if not intent:
        return None

    now = time.time()
    # 超时清理
    if now - intent.get("created_at", 0) > INTENT_TTL:
        del pending_intents[uid]
        return None

    # 轮数超限清理
    if intent.get("turns", 0) >= MAX_INTENT_TURNS:
        del pending_intents[uid]
        return None

    return intent


def set_pending_intent(uid: int, intent: dict):
    """存储待处理的意图。"""
    intent["created_at"] = time.time()
    intent["turns"] = 0
    pending_intents[uid] = intent


def advance_intent_turn(uid: int):
    """意图轮数+1。"""
    if uid in pending_intents:
        pending_intents[uid]["turns"] = pending_intents[uid].get("turns", 0) + 1


def resolve_intent(uid: int):
    """标记意图已完成。"""
    pending_intents.pop(uid, None)


def get_intent_hint(uid: int) -> str:
    """根据当前意图生成给模型的提示文本。"""
    intent = check_pending_intent(uid)
    if not intent:
        return ""

    intent_type = intent.get("intent", "")
    turns = intent.get("turns", 0)

    hints = {
        "search": f"用户之前说「{intent.get('trigger', '想查东西')}」，你正在帮用户查。"
                  f"如果用户已经告诉你要查什么了(本轮是第{turns+1}轮)，就给结果。"
                  f"如果还没有说明确切内容，问一个具体的问题来确认。",

        "remind": f"用户之前说「{intent.get('trigger', '要提醒')}」，你正在收集提醒信息"
                  f"(时间+内容)。第{turns+1}轮，缺什么就问什么。",

        "tell_story": f"用户想听故事。第{turns+1}轮，如果已经确定了主题就讲，否则问想听什么类型。",

        "recommend": f"用户之前问了推荐。第{turns+1}轮，如果偏好明确了就给推荐，否则继续了解需求。",
    }

    return hints.get(intent_type, "")
