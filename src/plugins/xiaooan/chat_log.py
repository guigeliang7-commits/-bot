"""小安对话日志系统（增强版）"""

import json
import os
import re
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .clean import clean_reply
from .config import DEEPSEEK_MODEL, ds_client
from .logger import log

CHAT_LOG_FILE = "xiaooan_chat_log.json"
MAX_LOG_DAYS = 3
MAX_MESSAGES_PER_USER = 30
SUMMARY_TRIGGER_MIN_MESSAGES = 3
SUMMARY_CONTEXT_MESSAGES = 15
SUMMARY_MAX_CHARS = 50
TIME_FMT = "%H:%M:%S"
DATE_FMT = "%Y-%m-%d"

_chatlog_lock = threading.RLock()


RECALL_PATTERNS = re.compile(
    r'('
    r'你今天和谁|跟谁聊|和谁说话|聊了什么|'
    r'今天都干了什么|今天做了什么|你今天忙吗|'
    r'有人找你|有谁找过你|你和.*聊了什么|'
    r'你今天.*干嘛|你都.*聊了啥'
    r')',
    re.IGNORECASE,
)


def _now() -> datetime:
    return datetime.now()


def _today_str() -> str:
    return _now().strftime(DATE_FMT)


def _time_str() -> str:
    return _now().strftime(TIME_FMT)


def _safe_json_dump(path: str, data: dict):
    """原子写入，避免写文件过程中损坏日志。"""
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)



def _default_user_entry(uname: str, gid: Optional[int], now_time: str) -> dict:
    return {
        "name": uname,
        "gid": gid,
        "messages": [],
        "summary": "",
        "topics": [],
        "first_at": now_time,
        "last_at": now_time,
        "msg_count": 0,
        "user_msg_count": 0,
        "bot_msg_count": 0,
        "summarized_count": 0,
        "last_summary_at": "",
        "last_topic_at": "",
    }



def _normalize_chat_log(data: Any) -> Dict[str, dict]:
    """兼容旧数据结构，尽量修复缺失字段。"""
    if not isinstance(data, dict):
        return {}

    normalized: Dict[str, dict] = {}
    for day, users in data.items():
        if not isinstance(day, str) or not isinstance(users, dict):
            continue

        normalized[day] = {}
        for uid_str, info in users.items():
            if not isinstance(info, dict):
                continue

            name = info.get("name") or str(uid_str)
            messages = info.get("messages")
            if not isinstance(messages, list):
                messages = []

            cleaned_messages: List[dict] = []
            for mm in messages[-MAX_MESSAGES_PER_USER:]:
                if not isinstance(mm, dict):
                    continue
                cleaned_messages.append({
                    "time": str(mm.get("time", ""))[:8],
                    "user": str(mm.get("user", ""))[:200],
                    "bot": str(mm.get("bot", ""))[:200],
                })

            msg_count = info.get("msg_count")
            if not isinstance(msg_count, int) or msg_count < 0:
                msg_count = len(cleaned_messages)

            user_entry = _default_user_entry(
                uname=name,
                gid=info.get("gid"),
                now_time=info.get("first_at") or _time_str(),
            )
            user_entry.update({
                "name": name,
                "gid": info.get("gid"),
                "messages": cleaned_messages,
                "summary": str(info.get("summary", "")),
                "topics": info.get("topics") if isinstance(info.get("topics"), list) else [],
                "first_at": str(info.get("first_at") or (cleaned_messages[0]["time"] if cleaned_messages else _time_str())),
                "last_at": str(info.get("last_at") or (cleaned_messages[-1]["time"] if cleaned_messages else _time_str())),
                "msg_count": msg_count,
                "user_msg_count": int(info.get("user_msg_count") or msg_count),
                "bot_msg_count": int(info.get("bot_msg_count") or msg_count),
                "summarized_count": int(info.get("summarized_count") or 0),
                "last_summary_at": str(info.get("last_summary_at") or ""),
                "last_topic_at": str(info.get("last_topic_at") or ""),
            })
            normalized[day][str(uid_str)] = user_entry

    return normalized



def _prune_old_days(data: Dict[str, dict]) -> Dict[str, dict]:
    cutoff = (_now() - timedelta(days=MAX_LOG_DAYS)).strftime(DATE_FMT)
    return {k: v for k, v in data.items() if isinstance(k, str) and k >= cutoff}



def _ensure_log_file_exists():
    with _chatlog_lock:
        if os.path.exists(CHAT_LOG_FILE):
            return
        try:
            _safe_json_dump(CHAT_LOG_FILE, {})
        except Exception as e:
            log.error(f"[日志] 初始化失败: {e}")



def _load_chat_log_unlocked() -> Dict[str, dict]:
    if not os.path.exists(CHAT_LOG_FILE):
        return {}

    try:
        with open(CHAT_LOG_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return _normalize_chat_log(raw)
    except json.JSONDecodeError as e:
        log.error(f"[日志] JSON损坏，已回退为空数据: {e}")
        return {}
    except Exception as e:
        log.error(f"[日志] 读取失败: {e}")
        return {}



def _save_chat_log_unlocked(data: Dict[str, dict]):
    try:
        _safe_json_dump(CHAT_LOG_FILE, _prune_old_days(data))
    except Exception as e:
        log.error(f"[日志] 保存失败: {e}")



def _load_chat_log() -> Dict[str, dict]:
    with _chatlog_lock:
        return _load_chat_log_unlocked()



def _save_chat_log(data: Dict[str, dict]):
    with _chatlog_lock:
        _save_chat_log_unlocked(data)



def _get_or_create_user_entry(data: Dict[str, dict], today: str, uid_str: str, uname: str, gid: Optional[int], now_time: str) -> dict:
    if today not in data:
        data[today] = {}
    if uid_str not in data[today] or not isinstance(data[today][uid_str], dict):
        data[today][uid_str] = _default_user_entry(uname=uname, gid=gid, now_time=now_time)

    entry = data[today][uid_str]
    if not entry.get("first_at"):
        entry["first_at"] = now_time
    if "messages" not in entry or not isinstance(entry["messages"], list):
        entry["messages"] = []
    if "topics" not in entry or not isinstance(entry["topics"], list):
        entry["topics"] = []
    return entry



def _update_topics_from_messages(entry: dict):
    """基于最近消息粗略提取话题关键词，给其他模块提供可复用上下文。"""
    try:
        recent_text = "\n".join(
            f"{m.get('user', '')}\n{m.get('bot', '')}"
            for m in entry.get("messages", [])[-10:]
        )
        tokens = re.findall(r"[\u4e00-\u9fffA-Za-z0-9_]{2,12}", recent_text)
        stopwords = {
            "小安", "今天", "这个", "那个", "什么", "然后", "已经", "一下", "就是", "因为",
            "所以", "我们", "你们", "他们", "不是", "没有", "可以", "怎么", "如果", "还是",
        }
        freq: Dict[str, int] = {}
        for token in tokens:
            if token in stopwords:
                continue
            freq[token] = freq.get(token, 0) + 1
        topics = [k for k, _ in sorted(freq.items(), key=lambda x: (-x[1], x[0]))[:5]]
        entry["topics"] = topics
        entry["last_topic_at"] = _time_str()
    except Exception as e:
        log.warning(f"[日志话题提取失败] {entry.get('name', '?')}: {e}")



def log_conversation(uid: int, uname: str, user_said: str, bot_replied: str, gid: Optional[int] = None):
    """记录一轮对话，保留兼容原接口。"""
    today = _today_str()
    now_time = _time_str()
    uid_str = str(uid)
    safe_user_said = str(user_said or "")
    safe_bot_replied = str(bot_replied or "")

    with _chatlog_lock:
        data = _prune_old_days(_load_chat_log_unlocked())
        entry = _get_or_create_user_entry(data, today, uid_str, uname, gid, now_time)

        entry["name"] = uname or entry.get("name") or uid_str
        entry["last_at"] = now_time
        entry["msg_count"] = int(entry.get("msg_count", 0)) + 1
        entry["user_msg_count"] = int(entry.get("user_msg_count", 0)) + 1
        entry["bot_msg_count"] = int(entry.get("bot_msg_count", 0)) + 1
        if gid is not None:
            entry["gid"] = gid

        entry["messages"].append({
            "time": now_time,
            "user": safe_user_said[:200],
            "bot": safe_bot_replied[:200],
        })
        entry["messages"] = entry["messages"][-MAX_MESSAGES_PER_USER:]

        _update_topics_from_messages(entry)
        _save_chat_log_unlocked(data)



def get_today_overview() -> str:
    today = _today_str()
    data = _load_chat_log()
    today_data = data.get(today, {})
    if not today_data:
        return "你今天还没有和任何人聊过天。"

    def _sort_key(item):
        info = item[1]
        return (info.get("last_at", ""), info.get("msg_count", 0), info.get("name", ""))

    lines: List[str] = []
    for uid_str, info in sorted(today_data.items(), key=_sort_key, reverse=True):
        name = info.get("name", uid_str)
        count = info.get("msg_count", 0)
        first = info.get("first_at", "?")
        last = info.get("last_at", "?")
        gid = info.get("gid")
        scene = f"群{gid}" if gid is not None else "私聊"
        summary = str(info.get("summary", "")).strip()
        topics = info.get("topics") or []

        line = f"· {name}（{scene}，{first}~{last}，{count}轮）"
        if topics:
            line += f"\n  话题：{'、'.join(map(str, topics[:5]))}"
        if summary:
            line += f"\n  摘要：{summary}"
        else:
            msgs = info.get("messages", [])[-3:]
            for mm in msgs:
                user_text = str(mm.get("user", ""))[:40]
                bot_text = str(mm.get("bot", ""))[:40]
                line += f"\n  {name}说「{user_text}」你回「{bot_text}」"
        lines.append(line)

    return "【你今天和这些人聊过天】\n" + "\n\n".join(lines)


async def _summarize_text(convo: str) -> str:
    r = await ds_client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[{
            "role": "user",
            "content": (
                f"请用{SUMMARY_MAX_CHARS}字以内概括这段对话，只保留事实、主要诉求、重要结果，"
                f"不要扩写，不要使用项目符号：\n\n{convo}"
            ),
        }],
        max_tokens=120,
        temperature=0.3,
    )
    content = (r.choices[0].message.content or "").strip()
    return clean_reply(content)[:SUMMARY_MAX_CHARS]


async def generate_chat_summaries():
    """为今天的对话生成摘要。

    兼容原接口，但修复并发覆盖问题：摘要更新和保存放在同一把锁下完成。
    """
    today = _today_str()

    with _chatlog_lock:
        data = _load_chat_log_unlocked()
        today_data = data.get(today)
        if not isinstance(today_data, dict) or not today_data:
            return

        # 先挑出需要摘要的对象，避免在锁内等待网络请求。
        pending: List[tuple[str, str, str]] = []
        for uid_str, info in today_data.items():
            if not isinstance(info, dict):
                continue
            if info.get("summary") and info.get("summarized_count") == info.get("msg_count"):
                continue

            msgs = info.get("messages", [])
            if len(msgs) < SUMMARY_TRIGGER_MIN_MESSAGES:
                continue

            name = info.get("name", uid_str)
            convo = "\n".join(
                f"{name}: {str(mm.get('user', ''))}\n小安: {str(mm.get('bot', ''))}"
                for mm in msgs[-SUMMARY_CONTEXT_MESSAGES:]
            )
            pending.append((uid_str, name, convo))

    if not pending:
        return

    results: Dict[str, str] = {}
    for uid_str, name, convo in pending:
        try:
            results[uid_str] = await _summarize_text(convo)
            log.info(f"[日志摘要] {name}: {results[uid_str]}")
        except Exception as e:
            log.warning(f"[日志摘要失败] {name}: {e}")

    if not results:
        return

    with _chatlog_lock:
        data = _load_chat_log_unlocked()
        today_data = data.get(today)
        if not isinstance(today_data, dict):
            return

        changed = False
        for uid_str, summary in results.items():
            info = today_data.get(uid_str)
            if not isinstance(info, dict):
                continue
            info["summary"] = summary
            info["summarized_count"] = int(info.get("msg_count", 0))
            info["last_summary_at"] = _time_str()
            changed = True

        if changed:
            _save_chat_log_unlocked(data)


_ensure_log_file_exists()
