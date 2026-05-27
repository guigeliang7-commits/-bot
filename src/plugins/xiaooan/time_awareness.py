"""
小安时间感知模块 v1.0
====================
负责判断当前对话与上次对话之间的时间关系。

只生成结构化 time_info，不生成 prompt 文本。
prompt 文本由 prompt_builder.py 负责。
"""

import re
from datetime import datetime, timedelta
from typing import Optional, Dict

try:
    from .timeline_memory import get_last_user_event
except ImportError:
    try:
        from timeline_memory import get_last_user_event
    except ImportError:
        get_last_user_event = None  # type: ignore

# ━━━━━━━━━━━━━━━━━━━━━━
#  时间常量（秒）
# ━━━━━━━━━━━━━━━━━━━━━━

SAME_TURN = 120             # 0-2 分钟
SHORT_PAUSE = 1800          # 2-30 分钟
MEDIUM_PAUSE = 21600        # 30 分钟 - 6 小时
LONG_PAUSE = 86400          # 6 小时 - 24 小时
NEXT_DAY = 259200           # 1-3 天
# 超过 3 天 = long_absence

# ━━━━━━━━━━━━━━━━━━━━━━
#  继续上下文匹配模式
# ━━━━━━━━━━━━━━━━━━━━━━

_CONTINUE_PATTERNS = re.compile(
    r"(继续|接着|刚才那个|刚才的|上次那个|上次的|"
    r"之前那个|之前的|那个问题|那个话题|"
    r"后来呢|然后呢|接下来呢|"
    r"接着聊|继续聊|接着看|继续看)",
    re.IGNORECASE,
)


# ━━━━━━━━━━━━━━━━━━━━━━
#  时间解析
# ━━━━━━━━━━━━━━━━━━━━━━

def _parse_timestamp(ts: str) -> Optional[datetime]:
    """解析 ISO 时间戳，兼容有无微秒和时区。失败返回 None。"""
    if not ts:
        return None
    try:
        # 去掉可能的时区后缀，统一按本地时间处理
        ts_clean = re.sub(r'[+Z]\S*$', '', ts.strip())
        # 尝试带微秒
        try:
            return datetime.strptime(ts_clean, "%Y-%m-%dT%H:%M:%S.%f")
        except ValueError:
            return datetime.strptime(ts_clean, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


# ━━━━━━━━━━━━━━━━━━━━━━
#  时间分类
# ━━━━━━━━━━━━━━━━━━━━━━

def classify_time_gap(elapsed_seconds: float) -> str:
    """将时间间隔（秒）分类为 gap_type 字符串。"""
    if elapsed_seconds < 0:
        return "no_history"
    if elapsed_seconds < SAME_TURN:
        return "same_turn"
    if elapsed_seconds < SHORT_PAUSE:
        return "short_pause"
    if elapsed_seconds < MEDIUM_PAUSE:
        return "medium_pause"
    if elapsed_seconds < LONG_PAUSE:
        return "long_pause"
    if elapsed_seconds < NEXT_DAY:
        return "next_day"
    return "long_absence"


def format_time_gap(elapsed_seconds: float) -> str:
    """将时间间隔（秒）转为自然语言短语。"""
    if elapsed_seconds < 0:
        return ""
    if elapsed_seconds < 120:
        return "刚刚"
    minutes = int(elapsed_seconds / 60)
    if minutes < 60:
        return f"{minutes}分钟前"
    hours = int(minutes / 60)
    if hours < 6:
        return f"{hours}小时前"
    if hours < 12:
        return "今天上午"
    if hours < 24:
        return "今天早些时候"
    days = int(hours / 24)
    if days == 1:
        return "昨天晚上"
    if days <= 3:
        return f"{days}天前"
    return f"{days}天前"


# ━━━━━━━━━━━━━━━━━━━━━━
#  主入口
# ━━━━━━━━━━━━━━━━━━━━━━

def get_time_awareness(
    user_id: int,
    current_time: Optional[datetime] = None,
    message: str = "",
) -> Dict:
    """
    获取当前对话的时间感知信息。

    参数:
        user_id: QQ 号
        current_time: 当前时间，默认 now()
        message: 用户当前消息，用于判断是否在延续上下文

    返回:
        time_info dict，至少包含 has_last_event 和 gap_type
    """
    if current_time is None:
        current_time = datetime.now()

    result: Dict = {
        "has_last_event": False,
        "gap_type": "no_history",
        "should_continue_context": False,
        "should_mention_time": False,
    }

    # 获取最近事件
    last = None
    if get_last_user_event is not None:
        try:
            last = get_last_user_event(user_id)
        except Exception:
            last = None

    if not last:
        return result

    # 解析时间
    ts = last.get("timestamp", "")
    last_dt = _parse_timestamp(ts)
    if last_dt is None:
        return result

    # 计算时间差
    elapsed = (current_time - last_dt).total_seconds()
    if elapsed < 0:
        # 时钟偏差，忽略
        return result

    gap_type = classify_time_gap(elapsed)
    elapsed_text = format_time_gap(elapsed)

    # 填充基础字段
    result.update({
        "has_last_event": True,
        "last_timestamp": ts,
        "elapsed_seconds": round(elapsed),
        "elapsed_text": elapsed_text,
        "gap_type": gap_type,
        "last_topics": last.get("topics", [])[:6],
        "last_user_summary": last.get("user_message_summary", ""),
        "last_bot_summary": last.get("bot_reply_summary", ""),
        "last_emotion": last.get("emotion", "neutral"),
        "last_importance": last.get("importance", 1),
    })

    # 判断是否在延续上下文
    if message and _CONTINUE_PATTERNS.search(message):
        result["should_continue_context"] = True

    # 判断是否应该提及时间（在 prompt 中）
    result["should_mention_time"] = _decide_mention_time(
        gap_type, result["should_continue_context"]
    )

    return result


def _decide_mention_time(gap_type: str, should_continue: bool) -> bool:
    """决定是否在 prompt 中提及时间信息。保守策略，避免 creepy。"""
    if gap_type in ("no_history", "same_turn"):
        return False
    if gap_type == "short_pause":
        return should_continue
    if gap_type in ("medium_pause", "long_pause", "next_day"):
        return should_continue
    # long_absence: 只在用户明确问"上次"时提
    if gap_type == "long_absence":
        return should_continue
    return False


def should_continue_context(message: str, time_info: Dict) -> bool:
    """
    判断用户是否在尝试延续上次对话。
    先检查 time_info 中已计算的 should_continue_context，
    再实时匹配 message。
    """
    if not message:
        return False
    if time_info.get("should_continue_context"):
        return True
    return bool(_CONTINUE_PATTERNS.search(message))


# ━━━━━━━━━━━━━━━━━━━━━━
#  辅助
# ━━━━━━━━━━━━━━━━━━━━━━

def get_gap_context_hint(time_info: Dict) -> str:
    """
    返回一个简短的上下文提示，供 reply_strategy 使用。
    不是 prompt 文本，是结构化的提示字符串。
    """
    if not time_info.get("has_last_event"):
        return "no_history"

    gap = time_info.get("gap_type", "no_history")
    continue_ctx = time_info.get("should_continue_context", False)

    hints = {
        "same_turn": "continuous" if continue_ctx else "fresh",
        "short_pause": "resume" if continue_ctx else "fresh",
        "medium_pause": "resume" if continue_ctx else "fresh",
        "long_pause": "resume" if continue_ctx else "fresh",
        "next_day": "reconnect" if continue_ctx else "fresh",
        "long_absence": "reconnect" if continue_ctx else "cold_start",
    }
    return hints.get(gap, "fresh")
