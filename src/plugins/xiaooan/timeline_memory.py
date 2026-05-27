"""
小安时间线记忆系统 v1.0
======================
独立于 memory.py 的轻量时间线事件记录与查询系统。

存储路径:
  memory_data/timeline/{user_id}/{date}.json   — 每人每天的时间线
  memory_data/global/{date}.json              — 全局每日索引

设计原则:
  - 所有 I/O 有 try-except 保护，写入失败不影响聊天主流程
  - 不依赖 memory.py 内部实现，仅复用目录结构
  - 不修改 memory_data/users/ 下的长期记忆文件
  - 全局文件只保存索引和摘要，不泄露私人原文
"""

import os
import re
import json
import time
import hashlib
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

try:
    from .logger import log
except ImportError:
    import logging
    log = logging.getLogger("timeline_memory")

# ━━━━━━━━━━━━━━━━━━━━━━
#  配置
# ━━━━━━━━━━━━━━━━━━━━━━

TIMELINE_DIR = os.path.join("memory_data", "timeline")
GLOBAL_DIR = os.path.join("memory_data", "global")
MAX_EVENTS_PER_USER_DAY = 200
MAX_GLOBAL_USERS = 50
MAX_SUMMARY_LENGTH = 120

_ensure_dirs_done = False


def _ensure_dirs():
    global _ensure_dirs_done
    if _ensure_dirs_done:
        return
    os.makedirs(TIMELINE_DIR, exist_ok=True)
    os.makedirs(GLOBAL_DIR, exist_ok=True)
    _ensure_dirs_done = True


# ━━━━━━━━━━━━━━━━━━━━━━
#  工具函数
# ━━━━━━━━━━━━━━━━━━━━━━

def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _now_time_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _gen_event_id(content: str = "") -> str:
    raw = f"{content}|{time.time()}|{id(content)}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def _atomic_write_json(filepath: str, data: Any):
    """原子写入 JSON（tmp + rename），写入失败不抛异常。"""
    try:
        tmp = filepath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, filepath)
    except Exception as e:
        log.warning(f"[时间线] 写入 {filepath} 失败: {e}")


def _safe_read_json(filepath: str, default: Any = None) -> Any:
    """安全读取 JSON，损坏或不存在时返回 default。"""
    try:
        if os.path.exists(filepath):
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, (dict, list)):
                return data
    except json.JSONDecodeError:
        log.warning(f"[时间线] JSON 损坏，已忽略: {filepath}")
    except Exception as e:
        log.warning(f"[时间线] 读取 {filepath} 失败: {e}")
    return default if default is not None else {}


# ━━━━━━━━━━━━━━━━━━━━━━
#  轻量关键词提取
# ━━━━━━━━━━━━━━━━━━━━━━

_STOP_WORDS_CN = frozenset(
    "的了是我你他她它们在有和就不也都要会可以可能"
    "这那个吗呢吧啊哦嗯哈呀嘛啦么什么怎么为什么"
    "到说去过来上下对被把从让给用跟很太好还没"
    "但如果因为所以虽然然后或者而且因此"
)

_STOP_WORDS_EN = frozenset({
    "the", "is", "a", "an", "and", "or", "but", "in", "on", "at",
    "to", "for", "of", "with", "by", "i", "you", "he", "she", "it",
    "we", "they", "me", "my", "your", "his", "her", "its",
})


def _extract_topics(text: str, max_topics: int = 8) -> List[str]:
    """轻量规则关键词提取，用于话题标签。"""
    if not text:
        return []
    keywords = set()

    for w in re.findall(r"[a-zA-Z]{2,}", text.lower()):
        if w not in _STOP_WORDS_EN:
            keywords.add(w)

    for seg in re.findall(r"[一-鿿]+", text):
        cleaned = ""
        for ch in seg:
            if ch not in _STOP_WORDS_CN:
                cleaned += ch
            else:
                if len(cleaned) >= 2:
                    keywords.add(cleaned[:4])
                cleaned = ""
        if len(cleaned) >= 2:
            keywords.add(cleaned[:4])
        if len(seg) >= 2:
            for i in range(len(seg) - 1):
                bi = seg[i:i+2]
                if not all(c in _STOP_WORDS_CN for c in bi):
                    keywords.add(bi)
        if len(seg) >= 3:
            for i in range(len(seg) - 2):
                tri = seg[i:i+3]
                keywords.add(tri)

    return list(keywords)[:max_topics]


# ━━━━━━━━━━━━━━━━━━━━━━
#  重要性评分
# ━━━━━━━━━━━━━━━━━━━━━━

def _score_importance(user_msg: str, bot_reply: str, emotion: str,
                      chat_type: str, rel_level: str) -> int:
    """规则评分 importance 1-5。"""
    score = 1
    combined = (user_msg or "") + (bot_reply or "")

    if len(combined) > 80:
        score += 1

    memory_triggers = ["记住", "别忘了", "以后", "提醒我", "下次", "记得"]
    for kw in memory_triggers:
        if kw in combined:
            score += 2
            break

    emotional_kw = ["开心", "难过", "伤心", "生气", "焦虑", "感动", "崩溃", "压力"]
    for kw in emotional_kw:
        if kw in user_msg:
            score += 1
            break

    task_kw = ["作业", "项目", "任务", "比赛", "考试", "明天", "计划", "决定"]
    for kw in task_kw:
        if kw in combined:
            score += 1
            break

    if chat_type == "private":
        score += 1

    if emotion in ("sad", "anxious", "angry", "grateful"):
        score += 1

    if rel_level in ("intimate", "special", "close"):
        score += 1

    return min(5, max(1, score))


# ━━━━━━━━━━━━━━━━━━━━━━
#  截断摘要
# ━━━━━━━━━━━━━━━━━━━━━━

def _truncate(text: str, max_len: int = MAX_SUMMARY_LENGTH) -> str:
    if not text:
        return ""
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[:max_len-3] + "..."


# ━━━━━━━━━━━━━━━━━━━━━━
#  核心 API
# ━━━━━━━━━━━━━━━━━━━━━━

def record_timeline_event(
    user_id: int,
    nickname: str = "",
    message: str = "",
    reply: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """
    记录一条时间线事件。

    参数:
        user_id: QQ 号
        nickname: 用户昵称
        message: 用户消息原文（会被截断摘要）
        reply: 机器人回复原文（会被截断摘要）
        metadata: 额外信息 dict，可包含:
            - group_id: int | None
            - chat_type: "private" | "group"
            - message_id: int
            - emotion: str
            - rel_level: str
            - memory_type: str (chat/task/preference/event/command)

    返回:
        event_id 字符串，或 None（写入失败时）
    """
    meta = metadata or {}
    uid_str = str(user_id)
    now = datetime.now()
    date_str = now.strftime("%Y-%m-%d")
    time_str = now.strftime("%H:%M:%S")
    ts = now.strftime("%Y-%m-%dT%H:%M:%S")

    chat_type = meta.get("chat_type", "private")
    group_id = meta.get("group_id")
    emotion = meta.get("emotion", "neutral")
    rel_level = meta.get("rel_level", "stranger")
    memory_type = meta.get("memory_type", "chat")

    user_summary = _truncate(message, MAX_SUMMARY_LENGTH)
    bot_summary = _truncate(reply, MAX_SUMMARY_LENGTH)
    topics = _extract_topics((message or "") + " " + (reply or ""))
    importance = _score_importance(
        message or "", reply or "", emotion, chat_type, rel_level
    )

    event = {
        "event_id": _gen_event_id(ts + (message or "")),
        "user_id": uid_str,
        "nickname": nickname or uid_str,
        "group_id": group_id,
        "chat_type": chat_type,
        "message_id": meta.get("message_id"),
        "timestamp": ts,
        "date": date_str,
        "time": time_str,
        "user_message_summary": user_summary,
        "bot_reply_summary": bot_summary,
        "topics": topics,
        "emotion": emotion,
        "importance": importance,
        "memory_type": memory_type,
        "created_at": ts,
    }

    # ── 写入用户时间线 ──
    try:
        _ensure_dirs()
        user_dir = os.path.join(TIMELINE_DIR, uid_str)
        os.makedirs(user_dir, exist_ok=True)
        filepath = os.path.join(user_dir, f"{date_str}.json")

        existing = _safe_read_json(filepath, default=[])
        if not isinstance(existing, list):
            existing = []
        existing.append(event)
        if len(existing) > MAX_EVENTS_PER_USER_DAY:
            existing = existing[-MAX_EVENTS_PER_USER_DAY:]

        _atomic_write_json(filepath, existing)
    except Exception as e:
        log.warning(f"[时间线] 写入用户 {uid_str} 事件失败: {e}")

    # ── 更新全局索引 ──
    try:
        _update_global_index(uid_str, nickname or uid_str, date_str, time_str,
                            chat_type, group_id, topics, importance, emotion)
    except Exception as e:
        log.warning(f"[时间线] 更新全局索引失败: {e}")

    return event["event_id"]


def _update_global_index(uid_str: str, nickname: str, date_str: str,
                         time_str: str, chat_type: str,
                         group_id: Optional[int],
                         topics: List[str], importance: int,
                         emotion: str):
    """更新全局每日索引。"""
    _ensure_dirs()
    filepath = os.path.join(GLOBAL_DIR, f"{date_str}.json")
    data = _safe_read_json(filepath, default={"date": date_str, "participants": []})

    participants = data.get("participants", [])
    if not isinstance(participants, list):
        participants = []

    # 查找或创建该用户的条目
    found = False
    for p in participants:
        if p.get("user_id") == uid_str:
            p["chat_count"] = p.get("chat_count", 0) + 1
            p["last_chat_time"] = time_str
            if topics:
                existing_topics = set(p.get("topics", []))
                existing_topics.update(topics[:5])
                p["topics"] = list(existing_topics)[:15]
            if importance >= 3:
                p.setdefault("important_count", 0)
                p["important_count"] += 1
            p["latest_emotion"] = emotion
            found = True
            break

    if not found:
        participants.append({
            "user_id": uid_str,
            "nickname": nickname,
            "chat_count": 1,
            "first_chat_time": time_str,
            "last_chat_time": time_str,
            "chat_type": chat_type,
            "group_id": group_id,
            "topics": topics[:8],
            "important_count": 1 if importance >= 3 else 0,
            "latest_emotion": emotion,
        })

    # 限制全局参与人数
    if len(participants) > MAX_GLOBAL_USERS:
        participants = participants[-MAX_GLOBAL_USERS:]

    data["participants"] = participants
    data["updated_at"] = _now_iso()
    _atomic_write_json(filepath, data)


# ━━━━━━━━━━━━━━━━━━━━━━
#  查询 API
# ━━━━━━━━━━━━━━━━━━━━━━

def get_user_timeline(
    user_id: int,
    date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 50,
) -> List[Dict]:
    """
    获取指定用户的时间线事件。

    date: 指定日期 "2026-05-01"，优先级高于 start_date/end_date
    start_date, end_date: 日期范围
    limit: 最大返回条数
    """
    uid_str = str(user_id)
    user_dir = os.path.join(TIMELINE_DIR, uid_str)

    if not os.path.isdir(user_dir):
        return []

    if date:
        start_date = date
        end_date = date

    results = []
    try:
        files = sorted(os.listdir(user_dir))
        for fname in files:
            if not fname.endswith(".json"):
                continue
            file_date = fname.replace(".json", "")
            if start_date and file_date < start_date:
                continue
            if end_date and file_date > end_date:
                continue

            filepath = os.path.join(user_dir, fname)
            events = _safe_read_json(filepath, default=[])
            if isinstance(events, list):
                results.extend(events)
    except Exception as e:
        log.warning(f"[时间线] 读取用户 {uid_str} 时间线失败: {e}")
        return []

    results.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return results[:limit]


def get_global_timeline(date: Optional[str] = None) -> Dict:
    """
    获取全局时间线（某一天的聊天参与者索引）。

    返回格式:
    {
      "date": "2026-05-01",
      "participants": [
        {
          "user_id": "...",
          "nickname": "...",
          "chat_count": 12,
          "first_chat_time": "10:23:00",
          "last_chat_time": "20:11:00",
          "topics": [...],
          "latest_emotion": "...",
          "important_count": 3,
        }
      ],
      "updated_at": "..."
    }
    """
    date_str = date or _today_str()
    filepath = os.path.join(GLOBAL_DIR, f"{date_str}.json")
    return _safe_read_json(filepath, default={"date": date_str, "participants": []})


def get_today_participants(date: Optional[str] = None) -> List[Dict]:
    """
    获取今天所有聊过天的用户列表（简要信息）。
    返回 participants 数组，每项含 user_id, nickname, chat_count, first/last_chat_time。
    """
    global_data = get_global_timeline(date)
    participants = global_data.get("participants", [])
    return sorted(participants, key=lambda x: x.get("last_chat_time", ""), reverse=True)


def search_timeline(
    user_id: Optional[int] = None,
    keyword: str = "",
    date: Optional[str] = None,
    limit: int = 20,
) -> List[Dict]:
    """
    搜索时间线事件。

    user_id: 限定用户，None 则搜索全局（仅限管理员使用）
    keyword: 关键词（在 user_message_summary, bot_reply_summary, topics 中搜索）
    date: 限定日期
    """
    if not keyword and not date:
        return []

    keyword_lower = (keyword or "").lower()

    if user_id is not None:
        # 单用户搜索
        events = get_user_timeline(user_id, date=date, limit=200)
        results = []
        for e in events:
            if keyword_lower:
                haystack = (
                    (e.get("user_message_summary", "") or "") + " " +
                    (e.get("bot_reply_summary", "") or "") + " " +
                    " ".join(e.get("topics", []))
                ).lower()
                if keyword_lower not in haystack:
                    continue
            results.append(e)
        return results[:limit]
    else:
        # 全局搜索（遍历所有用户目录）
        results = []
        try:
            _ensure_dirs()
            if not os.path.isdir(TIMELINE_DIR):
                return []
            for uid_str in os.listdir(TIMELINE_DIR):
                user_dir = os.path.join(TIMELINE_DIR, uid_str)
                if not os.path.isdir(user_dir):
                    continue
                for fname in os.listdir(user_dir):
                    if date and fname != f"{date}.json":
                        continue
                    if not fname.endswith(".json"):
                        continue
                    filepath = os.path.join(user_dir, fname)
                    events = _safe_read_json(filepath, default=[])
                    if not isinstance(events, list):
                        continue
                    for e in events:
                        if keyword_lower:
                            haystack = (
                                (e.get("user_message_summary", "") or "") + " " +
                                (e.get("bot_reply_summary", "") or "") + " " +
                                " ".join(e.get("topics", []))
                            ).lower()
                            if keyword_lower not in haystack:
                                continue
                        results.append(e)
        except Exception as e:
            log.warning(f"[时间线] 全局搜索失败: {e}")
            return []

        results.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        return results[:limit]


# ━━━━━━━━━━━━━━━━━━━━━━
#  辅助查询
# ━━━━━━━━━━━━━━━━━━━━━━

def get_last_user_event(user_id: int) -> Optional[Dict]:
    """获取用户最近一次时间线事件，没有则返回 None。
    返回的事件包含: timestamp, date, time, user_message_summary,
    bot_reply_summary, topics, emotion, importance。
    """
    events = get_user_timeline(user_id, limit=1)
    return events[0] if events else None


def get_last_event_about(user_id: int, keyword: str) -> Optional[Dict]:
    """获取某用户最后一次聊到某关键词的事件。"""
    results = search_timeline(user_id=user_id, keyword=keyword, limit=1)
    return results[0] if results else None


def get_recent_user_activity(user_id: int, days: int = 3) -> List[Dict]:
    """获取某用户最近 N 天的所有时间线事件。"""
    today = datetime.now()
    start = (today - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    end = today.strftime("%Y-%m-%d")
    return get_user_timeline(user_id, start_date=start, end_date=end, limit=200)
