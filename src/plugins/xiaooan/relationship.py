"""小安关系系统"""

import threading
from datetime import datetime, timedelta
from typing import Optional

from .config import MASTER_IDS
from .logger import log
from .memory import _mem_lock, _load_mem_unlocked, _save_mem_unlocked, _ensure_user_unlocked


def update_relationship(uid: str, name: str, is_private: bool = False,
                        emotional_event: bool = False) -> str:
    uid = str(uid).strip()
    with _mem_lock:
        d = _load_mem_unlocked()
        u = _ensure_user_unlocked(d, uid, name)
        if not u:
            return "stranger"

        rel = u["relationship"]
        rel["interaction_count"] = rel.get("interaction_count", 0) + 1
        rel["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M")

        if is_private:
            rel["private_chat_count"] = rel.get("private_chat_count", 0) + 1
            rel["trust_score"] = min(100, rel.get("trust_score", 0) + 2)

        if emotional_event:
            rel["emotional_bond"] = min(100, rel.get("emotional_bond", 0) + 3)

        today = datetime.now().strftime("%Y-%m-%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        if rel.get("last_active_date") == today:
            pass
        elif rel.get("last_active_date") == yesterday:
            rel["consecutive_days"] = rel.get("consecutive_days", 0) + 1
            rel["last_active_date"] = today
        else:
            rel["consecutive_days"] = 1
            rel["last_active_date"] = today

        cnt = rel["interaction_count"]
        priv = rel.get("private_chat_count", 0)
        days = rel.get("consecutive_days", 0)
        bond = rel.get("emotional_bond", 0)
        old_level = rel.get("level", "stranger")

        if int(uid) in MASTER_IDS:
            rel["level"] = "special"
        elif cnt >= 200 or (priv >= 50 and days >= 14) or bond >= 60:
            rel["level"] = "intimate"
        elif cnt >= 50 or (priv >= 15 and days >= 5) or bond >= 30:
            rel["level"] = "close"
        elif cnt >= 10 or days >= 3:
            rel["level"] = "familiar"
        else:
            rel["level"] = "stranger"

        if rel["level"] != old_level:
            log.info(f"[关系变化] {name}: {old_level} -> {rel['level']}")

        _save_mem_unlocked(d)
        return rel["level"]


def get_relationship(uid: str) -> str:
    uid = str(uid).strip()
    with _mem_lock:
        d = _load_mem_unlocked()
        if uid not in d["users"]:
            return "stranger"
        return d["users"][uid].get("relationship", {}).get("level", "stranger")


def save_topic(uid: str, topic: str):
    uid = str(uid).strip()
    with _mem_lock:
        d = _load_mem_unlocked()
        _ensure_user_unlocked(d, uid)
        topics = d["users"][uid].get("recent_topics", [])
        topics.append({
            "topic": topic,
            "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "followed_up": False
        })
        d["users"][uid]["recent_topics"] = topics[-8:]
        _save_mem_unlocked(d)


def get_followup_topic(uid: str) -> Optional[dict]:
    uid = str(uid).strip()
    with _mem_lock:
        d = _load_mem_unlocked()
        if uid not in d["users"]:
            return None
        topics = d["users"][uid].get("recent_topics", [])
        for t in reversed(topics):
            if not t.get("followed_up"):
                t["followed_up"] = True
                _save_mem_unlocked(d)
                return t
        return None


def get_latest_topic(uid: str) -> str:
    uid = str(uid).strip()
    with _mem_lock:
        d = _load_mem_unlocked()
        if uid not in d["users"]:
            return ""
        topics = d["users"][uid].get("recent_topics", [])
        if not topics:
            return ""
        return topics[-1].get("topic", "")