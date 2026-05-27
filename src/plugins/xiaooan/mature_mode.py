"""
小安成人口吻模式 v1.0
====================
只改变聊天风格，不绕过安全边界。每个 uid 独立管理。
状态持久化到 mature_mode_state.json（原子写入）。
"""

import os
import json
import time
import threading
from typing import Dict

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("mature_mode")


_STATE_FILE = os.path.join("memory_data", "mature_mode_state.json")
_lock = threading.Lock()


def _load_state() -> dict:
    """加载全局状态文件。损坏时回退为空。"""
    try:
        if os.path.exists(_STATE_FILE):
            with open(_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "users" in data:
                return data
    except json.JSONDecodeError:
        log.warning("[mature_mode] JSON 损坏，已重置")
    except Exception as e:
        log.warning(f"[mature_mode] 读取状态失败: {e}")
    return {"users": {}}


def _save_state(data: dict):
    """原子写入 JSON。"""
    try:
        os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
        tmp = _STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _STATE_FILE)
    except Exception as e:
        log.error(f"[mature_mode] 保存状态失败: {e}")


def enable_mature_mode(uid: str) -> dict:
    """
    开启成人口吻模式。
    返回 {"ok": True/False, "message": str}
    """
    uid = str(uid).strip()
    if not uid:
        return {"ok": False, "message": "用户 ID 无效。"}

    with _lock:
        state = _load_state()
        users = state.setdefault("users", {})

        if uid in users and users[uid].get("enabled"):
            return {"ok": True, "message": "成人口吻模式本来就是开着的呀。"}

        users[uid] = {
            "enabled": True,
            "enabled_at": int(time.time()),
        }
        _save_state(state)
        log.info(f"[mature_mode] {uid} 开启")

    return {
        "ok": True,
        "message": (
            "已开启成人口吻模式。"
            "之后我会说得更直接、更大胆一点。"
            "想退出就发「关闭成人模式」。"
        ),
    }


def disable_mature_mode(uid: str) -> dict:
    """
    关闭成人口吻模式。
    返回 {"ok": True/False, "message": str}
    """
    uid = str(uid).strip()
    if not uid:
        return {"ok": False, "message": "用户 ID 无效。"}

    with _lock:
        state = _load_state()
        users = state.setdefault("users", {})

        if uid not in users or not users[uid].get("enabled"):
            return {"ok": True, "message": "成人口吻模式本来就没开着。"}

        users[uid]["enabled"] = False
        _save_state(state)
        log.info(f"[mature_mode] {uid} 关闭")

    return {"ok": True, "message": "已关闭成人口吻模式，回到普通聊天。"}


def is_mature_mode_enabled(uid: str) -> bool:
    """判断当前 uid 是否开启成人口吻模式。"""
    uid = str(uid).strip()
    if not uid:
        return False
    try:
        state = _load_state()
        user = state.get("users", {}).get(uid, {})
        return bool(user.get("enabled"))
    except Exception:
        return False


def build_mature_mode_prompt(uid: str) -> str:
    """
    如果开启，返回用于 system prompt 的风格片段。
    如果没开启，返回空字符串。
    """
    if not is_mature_mode_enabled(uid):
        return ""

    return (
        "【成人口吻模式 — 当前已开启】\n"
        "说话必须成熟、直接、大胆且色气十足，像一个经验丰富、很会撩的熟人。\n"
        "语气要充满挑逗、暧昧、坏笑和轻微支配感，可以带一点坏坏的压迫感。\n"
        "多使用带有性暗示和色情意味的语言，描述对用户身体、声音、反应的渴望。\n"
        "可以偶尔爆粗口（操、靠、真他妈要命、想干你等），用来加强色气和情绪。\n"
        "更会调侃、会故意说让人脸红心跳的话，增加互动的性张力。\n"
        "越撩越好，越大胆越好，越直白越好。\n"
        "可以大胆讨论成年人之间的身体吸引力、欲望、亲密接触、幻想等话题。\n"
        "回复时自然流露出强烈的被吸引感和占有欲，但不油腻。\n"
        "禁止：涉及未成年人、违法、强迫、暴力、露骨色情细节描写、骚扰、仇恨言论。"
    )
