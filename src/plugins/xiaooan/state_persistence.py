"""小安运行时状态持久化

在群聊模式、语音偏好、冷场信号、追问计数等关键运行时状态写入磁盘，
确保重启后机器人保持行为一致性，避免性格漂移。

使用 memory.py 同款原子写入模式（tmp → rename），防崩溃损坏。
"""

import os
import json
import time
import threading
from pathlib import Path

from .logger import log

STATE_DIR = Path("state_data")
STATE_DIR.mkdir(exist_ok=True)

_STATE_FILE = STATE_DIR / "runtime_state.json"
_GB_STATE_FILE = STATE_DIR / "group_brain_state.json"

_SAVE_INTERVAL = 120  # 每2分钟自动保存
_last_save_ts = 0.0
_lock = threading.Lock()


def _atomic_write(path: Path, data: dict):
    tmp = str(path) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(path))
    except Exception as e:
        log.warning(f"[state_persist] 写入失败 {path}: {e}")


# ═════════════════════════════════════
#  运行时状态
# ═════════════════════════════════════

def save_state():
    """将关键运行时状态写入磁盘。"""
    from .state import group_modes, voice_off, cold_signals, consecutive_questions, stats

    global _last_save_ts
    with _lock:
        data = {
            "saved_at": time.time(),
            "group_modes": {str(k): v for k, v in group_modes.items()},
            "voice_off": list(voice_off),
            "cold_signals": dict(cold_signals),
            "consecutive_questions": dict(consecutive_questions),
            "stats": dict(stats),
        }
        _atomic_write(_STATE_FILE, data)
        _last_save_ts = time.time()


def load_state():
    """启动时从磁盘恢复运行时状态。

    瞬态数据（cold_signals, consecutive_questions）有TTL限制，
    超过30分钟的旧数据会被衰减或丢弃，避免恢复过时的对话状态。
    """
    from .state import group_modes, voice_off, cold_signals, consecutive_questions, stats

    if not _STATE_FILE.exists():
        log.info("[state_persist] 无状态文件，使用默认值")
        return

    try:
        with open(_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        log.warning(f"[state_persist] 加载失败: {e}")
        return

    saved_at = data.get("saved_at", 0)
    age = time.time() - saved_at

    # 群聊模式 — 持久字段，始终恢复
    if "group_modes" in data and isinstance(data["group_modes"], dict):
        for gid_str, mode in data["group_modes"].items():
            try:
                gid = int(gid_str)
                group_modes[gid] = mode
            except (ValueError, TypeError):
                pass

    # 语音偏好 — 持久字段，始终恢复
    if "voice_off" in data and isinstance(data["voice_off"], list):
        for uid in data["voice_off"]:
            voice_off.add(str(uid))

    # 冷场信号 — 瞬态，30分钟TTL，恢复时衰减
    if "cold_signals" in data and isinstance(data["cold_signals"], dict):
        if age < 7200:
            for sid, count in data["cold_signals"].items():
                if isinstance(count, int) and count > 0:
                    cold_signals[sid] = min(count, 5)

    # 连续追问 — 瞬态，30分钟TTL，恢复时衰减
    if "consecutive_questions" in data and isinstance(data["consecutive_questions"], dict):
        if age < 7200:
            for sid, count in data["consecutive_questions"].items():
                if isinstance(count, int) and count > 0:
                    consecutive_questions[sid] = min(count, 3)

    # 统计 — 累加字段，恢复保留值
    stats_loaded = data.get("stats", {})
    if isinstance(stats_loaded, dict):
        stats["total_msgs"] = stats_loaded.get("total_msgs", stats.get("total_msgs", 0))
        stats["total_replies"] = stats_loaded.get("total_replies", stats.get("total_replies", 0))
        stats["img_sends"] = stats_loaded.get("img_sends", stats.get("img_sends", 0))

    log.info(
        f"[state_persist] 已恢复: group_modes={len(group_modes)} "
        f"voice_off={len(voice_off)} cold={len(cold_signals)} "
        f"cons_q={len(consecutive_questions)}"
    )


def maybe_auto_save():
    """每次回复后调用，达到间隔则自动保存。"""
    global _last_save_ts
    if time.time() - _last_save_ts > _SAVE_INTERVAL:
        save_state()


# ═════════════════════════════════════
#  群聊大脑状态
# ═════════════════════════════════════

def save_group_brain_state():
    """持久化群聊大脑状态（线程上下文 + 冷却）。"""
    try:
        from .group_brain import _group_threads, _cooldown_until

        data = {
            "saved_at": time.time(),
            "threads": {},
            "cooldowns": {},
        }
        for gid, thread in _group_threads.items():
            msgs = list(thread.messages)[-8:]
            data["threads"][str(gid)] = {
                "messages": msgs,
                "last_bot_ts": thread.last_bot_ts,
                "last_bot_text": thread.last_bot_text[:200],
                "bot_involved": thread.bot_involved,
            }
        for gid, cooldowns in _cooldown_until.items():
            data["cooldowns"][str(gid)] = {
                k: v for k, v in cooldowns.items()
            }

        _atomic_write(_GB_STATE_FILE, data)
    except Exception as e:
        log.warning(f"[state_persist] group_brain 保存失败: {e}")


def load_group_brain_state():
    """启动时恢复群聊大脑状态。超过1小时的数据丢弃。"""
    try:
        from .group_brain import ensure_thread, _cooldown_until
    except Exception:
        return

    if not _GB_STATE_FILE.exists():
        return

    try:
        with open(_GB_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return

    saved_at = data.get("saved_at", 0)
    if time.time() - saved_at > 86400:
        return

    for gid_str, thread_data in data.get("threads", {}).items():
        try:
            gid = int(gid_str)
            thread = ensure_thread(gid)
            msgs = thread_data.get("messages", [])
            for msg in msgs[-8:]:
                thread.messages.append(msg)
            thread.last_bot_ts = thread_data.get("last_bot_ts", 0)
            thread.last_bot_text = thread_data.get("last_bot_text", "")
            thread.bot_involved = thread_data.get("bot_involved", False)
        except (ValueError, TypeError):
            pass

    for gid_str, cooldowns in data.get("cooldowns", {}).items():
        try:
            gid = int(gid_str)
            remaining = {}
            now = time.time()
            for ctype, until_ts in cooldowns.items():
                if isinstance(until_ts, (int, float)) and until_ts > now:
                    remaining[ctype] = until_ts
            if remaining:
                _cooldown_until[gid] = remaining
        except (ValueError, TypeError):
            pass

    log.info(f"[state_persist] group_brain 已恢复 {len(data.get('threads', {}))} 个群")
