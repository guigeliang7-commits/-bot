"""
小安群管理 v1.0
===============
入群欢迎、关键词回复/警告、投票系统、禁言管理。

存储：memory_data/group_config/{gid}.json
"""

import os
import re
import json
import time
import threading
from datetime import datetime
from typing import Optional, List, Dict, Any

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("group_manager")

GM_DIR = os.path.join("memory_data", "group_config")
_lock = threading.RLock()


def _ensure_dirs():
    os.makedirs(GM_DIR, exist_ok=True)


def _config_path(gid: int) -> str:
    return os.path.join(GM_DIR, f"{gid}.json")


def load_config(gid: int) -> dict:
    _ensure_dirs()
    path = _config_path(gid)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return _default_config()


def save_config(gid: int, cfg: dict):
    _ensure_dirs()
    cfg["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    path = _config_path(gid)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as e:
        log.warning(f"[群管理] 写入失败 {gid}: {e}")


def _default_config() -> dict:
    return {
        "welcome_enabled": True,
        "welcome_message": "欢迎 {name} 进群！",
        "auto_rules": [],       # [{keyword, reply, warn, action}]
        "muted_users": {},      # {uid: expires_ts}
        "polls": {},            # {poll_id: {question, options, votes, created_by, expires}}
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ── 入群欢迎 ──

def get_welcome(gid: int, name: str = "", uid: int = 0) -> Optional[str]:
    cfg = load_config(gid)
    if not cfg.get("welcome_enabled"):
        return None
    msg = cfg.get("welcome_message", "欢迎 {name} 进群！")
    return msg.replace("{name}", name or str(uid)).replace("{uid}", str(uid))


def set_welcome(gid: int, enabled: bool = True, message: str = None):
    with _lock:
        cfg = load_config(gid)
        cfg["welcome_enabled"] = enabled
        if message:
            cfg["welcome_message"] = message
        save_config(gid, cfg)


# ── 关键词规则 ──

def add_rule(gid: int, keyword: str, reply: str = "",
             warn: bool = False, action: str = "") -> dict:
    """添加一条关键词规则。action: mute/kick/none"""
    with _lock:
        cfg = load_config(gid)
        rule = {
            "keyword": keyword,
            "reply": reply,
            "warn": warn,
            "action": action,
            "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        cfg["auto_rules"].append(rule)
        save_config(gid, cfg)
        return rule


def remove_rule(gid: int, keyword: str) -> int:
    with _lock:
        cfg = load_config(gid)
        before = len(cfg["auto_rules"])
        cfg["auto_rules"] = [r for r in cfg["auto_rules"]
                             if r.get("keyword", "") != keyword]
        removed = before - len(cfg["auto_rules"])
        if removed:
            save_config(gid, cfg)
        return removed


def check_rules(gid: int, text: str) -> List[dict]:
    """检查消息是否匹配任何关键词规则，返回匹配的规则列表。"""
    cfg = load_config(gid)
    matched = []
    for rule in cfg.get("auto_rules", []):
        kw = rule.get("keyword", "")
        if kw and kw in text:
            matched.append(rule)
    return matched


# ── 投票系统 ──

def create_poll(gid: int, question: str, options: List[str],
                creator_uid: int, duration_minutes: int = 30) -> str:
    """创建投票，返回 poll_id。"""
    with _lock:
        cfg = load_config(gid)
        poll_id = f"poll_{int(time.time() * 1000)}"
        cfg["polls"][poll_id] = {
            "question": question,
            "options": {opt: [] for opt in options},   # {option: [uid_list]}
            "voters": set(),
            "created_by": creator_uid,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "expires": time.time() + duration_minutes * 60,
        }
        save_config(gid, cfg)
        return poll_id


def vote_poll(gid: int, poll_id: str, uid: int, option: str) -> Optional[str]:
    """投票，返回状态消息。"""
    with _lock:
        cfg = load_config(gid)
        poll = cfg["polls"].get(poll_id)
        if not poll:
            return "这个投票不存在或已结束"
        if time.time() > poll.get("expires", 0):
            return "投票已结束"
        if str(uid) in poll.get("voters", set()):
            return "你已经投过票了"
        if option not in poll["options"]:
            return f"选项「{option}」不存在"

        poll["voters"].add(str(uid))
        poll["options"][option].append(str(uid))
        save_config(gid, cfg)
        return None  # None 表示成功


def get_poll_result(gid: int, poll_id: str) -> Optional[str]:
    """获取投票结果文本。"""
    cfg = load_config(gid)
    poll = cfg["polls"].get(poll_id)
    if not poll:
        return None

    lines = [f"投票：{poll['question']}\n"]
    total = len(poll.get("voters", set()))
    for opt, voters in poll["options"].items():
        bar = "█" * min(len(voters), 20)
        lines.append(f"  {opt}: {len(voters)}票 {bar}")
    lines.append(f"\n总票数：{total}")
    return "\n".join(lines)


def expire_polls(gid: int):
    """清理过期投票。"""
    with _lock:
        cfg = load_config(gid)
        now = time.time()
        expired = [pid for pid, p in cfg["polls"].items()
                   if now > p.get("expires", 0)]
        if expired:
            for pid in expired:
                del cfg["polls"][pid]
            save_config(gid, cfg)
            log.info(f"[群管理] 清理{len(expired)}个过期投票 gid={gid}")


# ── 禁言管理 ──

def mute_user(gid: int, uid: int, duration_minutes: int = 10) -> float:
    """记录禁言（需要配合 OneBot API 实际执行）。"""
    expires = time.time() + duration_minutes * 60
    with _lock:
        cfg = load_config(gid)
        cfg["muted_users"][str(uid)] = expires
        save_config(gid, cfg)
    return expires


def unmute_user(gid: int, uid: int):
    with _lock:
        cfg = load_config(gid)
        cfg["muted_users"].pop(str(uid), None)
        save_config(gid, cfg)


def is_muted(gid: int, uid: int) -> bool:
    cfg = load_config(gid)
    expires = cfg["muted_users"].get(str(uid), 0)
    if expires and time.time() < expires:
        return True
    if expires:
        unmute_user(gid, uid)
    return False


# ── 统计 ──

def get_group_stats(gid: int) -> dict:
    cfg = load_config(gid)
    return {
        "rules_count": len(cfg.get("auto_rules", [])),
        "active_polls": len([p for p in cfg["polls"].values()
                             if time.time() < p.get("expires", 0)]),
        "muted_count": len([e for e in cfg["muted_users"].values()
                            if e > time.time()]),
        "welcome_enabled": cfg.get("welcome_enabled", True),
    }
