"""小安 Web 管理面板 API"""

import os
import json
import time
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from .logger import log

# ── 在 NoneBot 的 FastAPI app 上挂载路由 ──

_WEB_DIR = Path(__file__).parent
_HTML_PATH = _WEB_DIR / "web_ui.html"

_datastate_lock = threading.Lock()


def _get_nb_app():
    """延迟获取 NoneBot 的 FastAPI app，避免启动时序问题。"""
    from nonebot import get_app
    try:
        from nonebot import get_driver
        if not get_driver()._started:
            raise RuntimeError("driver not ready")
    except Exception:
        pass
    return get_app()


def _json_dumps(obj) -> str:
    """安全 JSON 序列化（处理 datetime 等类型）。"""
    def _default(o):
        if isinstance(o, (datetime,)):
            return o.isoformat()
        if hasattr(o, "isoformat"):
            return o.isoformat()
        return str(o)
    return json.dumps(obj, ensure_ascii=False, indent=2, default=_default)


# ════════════════════════════════════════════
#  健康检查 & 基础数据
# ════════════════════════════════════════════

def _get_stats() -> dict:
    from .state import stats as s
    d = dict(s)
    try:
        from datetime import datetime as dt
        started = dt.fromisoformat(d["started_at"])
        uptime = dt.now() - started
        d["uptime"] = str(uptime).split(".")[0]
    except Exception:
        d["uptime"] = "?"
    return d


def _get_memory_data():
    from .memory import _ml as _load_all
    with _datastate_lock:
        return _load_all()


def _save_memory_data(data):
    from .memory import _ms as _save_all
    with _datastate_lock:
        _save_all(data)


def _get_all_users():
    data = _get_memory_data()
    users = {}
    for uid, info in data.get("users", {}).items():
        rel = info.get("relationship", {})
        users[uid] = {
            "uid": uid,
            "name": info.get("name", uid),
            "relationship": rel.get("level", "stranger"),
            "interaction_count": rel.get("interaction_count", 0),
            "trust_score": rel.get("trust_score", 0),
            "emotional_bond": rel.get("emotional_bond", 0),
            "consecutive_days": rel.get("consecutive_days", 0),
            "poke_count": rel.get("poke_count", 0),
            "first_seen": rel.get("first_seen", ""),
            "last_seen": rel.get("last_seen", ""),
            "fact_count": len(info.get("facts", [])),
            "long_term_count": len(info.get("long_term", [])),
            "interests": info.get("profile", {}).get("interests", []),
        }
    return users


# ════════════════════════════════════════════
#  构建 FastAPI 子应用
# ════════════════════════════════════════════

web_app = FastAPI(title="小安管理面板", docs_url=None, redoc_url=None)


@web_app.get("/", response_class=HTMLResponse)
async def serve_ui():
    if _HTML_PATH.exists():
        return HTMLResponse(_HTML_PATH.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Web UI not found</h1>", status_code=404)


@web_app.get("/api/ping")
async def ping():
    from .state import stats
    return {"ok": True, "started_at": stats.get("started_at", "?")}


# ── 仪表盘 ──

@web_app.get("/api/dashboard")
async def dashboard():
    from .state import active, group_modes
    from .prompt_builder import get_daily_mood
    from .config import BOT_NAME

    mood = get_daily_mood()
    memory_data = _get_memory_data()
    users = _get_all_users()
    total_facts = sum(u["fact_count"] for u in users.values())

    now = time.time()
    active_list = []
    for uid, c in active.items():
        gap = int(now - c.get("last", now))
        active_list.append({
            "uid": uid,
            "name": c.get("name", uid),
            "gap_sec": gap,
            "gap_str": f"{gap // 60}分{gap % 60}秒前" if gap < 3600 else f"{gap // 3600}小时前",
            "is_group": bool(c.get("gid")),
            "gid": c.get("gid"),
            "awaiting_reply": c.get("awaiting_reply", False),
        })

    return {
        "bot_name": BOT_NAME,
        "stats": _get_stats(),
        "mood": mood,
        "user_count": len(users),
        "total_facts": total_facts,
        "active_users": len(active_list),
        "active_list": sorted(active_list, key=lambda x: x["gap_sec"])[:20],
        "group_modes": {str(k): v for k, v in group_modes.items()},
        "voice_off_count": _get_voice_off_count(),
    }


def _get_voice_off_count():
    from .state import voice_off
    return len(voice_off)


# ── 用户列表 ──

@web_app.get("/api/users")
async def list_users(sort_by: str = Query("interaction_count", description="排序字段"),
                     order: str = Query("desc", description="asc/desc"),
                     limit: int = Query(50)):
    users = _get_all_users()
    lst = list(users.values())
    reverse = order == "desc"
    if sort_by in ("interaction_count", "fact_count", "trust_score", "emotional_bond",
                   "consecutive_days", "long_term_count", "poke_count"):
        lst.sort(key=lambda x: x.get(sort_by, 0), reverse=reverse)
    elif sort_by == "name":
        lst.sort(key=lambda x: x.get("name", ""), reverse=reverse)
    return {"users": lst[:limit], "total": len(users)}


# ── 用户详情 ──

@web_app.get("/api/users/{uid}")
async def get_user(uid: str):
    data = _get_memory_data()
    if uid not in data.get("users", {}):
        raise HTTPException(404, "用户不存在")
    u = data["users"][uid]
    rel = u.get("relationship", {})
    prof = u.get("profile", {})

    # 短期记忆
    short_term = u.get("short_term", [])[-20:]
    facts = u.get("facts", [])[-50:]
    long_term = u.get("long_term", [])[-50:]
    summaries = u.get("conversation_summaries", [])[-20:]

    return {
        "uid": uid,
        "name": u.get("name", uid),
        "relationship": {
            "level": rel.get("level", "stranger"),
            "interaction_count": rel.get("interaction_count", 0),
            "private_chat_count": rel.get("private_chat_count", 0),
            "consecutive_days": rel.get("consecutive_days", 0),
            "trust_score": rel.get("trust_score", 0),
            "emotional_bond": rel.get("emotional_bond", 0),
            "poke_count": rel.get("poke_count", 0),
            "first_seen": rel.get("first_seen", ""),
            "last_seen": rel.get("last_seen", ""),
        },
        "profile": {
            "interests": prof.get("interests", []),
            "personality_traits": prof.get("personality_traits", {}),
        },
        "facts": facts,
        "short_term": short_term,
        "long_term_snapshots": [s.get("summary", s) if isinstance(s, dict) else s for s in long_term],
        "summaries": summaries,
        "knowledge_count": _get_kb_count(uid),
        "diary_dates": _get_diary_dates(uid),
    }


# ── 删除记忆（按关键词） ──

@web_app.delete("/api/users/{uid}/memory")
async def delete_memory(uid: str, keyword: str = Query(..., description="删除含此关键词的记忆")):
    from .memory import mem_del
    try:
        mem_del(uid, keyword)
        return {"ok": True, "uid": uid, "keyword": keyword}
    except Exception as e:
        raise HTTPException(500, str(e))


# ── 删除单条记忆（按索引） ──

@web_app.delete("/api/users/{uid}/memory/{index}")
async def delete_memory_by_index(uid: str, index: int, mem_type: str = Query("facts")):
    data = _get_memory_data()
    if uid not in data.get("users", {}):
        raise HTTPException(404, "用户不存在")
    container = data["users"][uid].get(mem_type, [])
    if index < 0 or index >= len(container):
        raise HTTPException(400, "索引超出范围")
    removed = container.pop(index)
    _save_memory_data(data)
    return {"ok": True, "removed": str(removed)[:200]}


# ── 对话日志 ──

@web_app.get("/api/chat-log")
async def get_chat_log(uid: Optional[str] = None, date: Optional[str] = None):
    from .chat_log import _load_chat_log as load_log, get_today_overview

    if uid:
        data = load_log()
        target_date = date or datetime.now().strftime("%Y-%m-%d")
        if target_date not in data or uid not in data[target_date]:
            return {"date": target_date, "uid": uid, "messages": [], "count": 0}
        info = data[target_date][uid]
        return {
            "date": target_date,
            "uid": uid,
            "name": info.get("name", uid),
            "messages": info.get("messages", [])[-30:],
            "count": len(info.get("messages", [])),
        }
    else:
        overview = get_today_overview()
        return {"overview": overview}


# ── 日记 ──

@web_app.get("/api/diary/{uid}")
async def list_diary(uid: str):
    dates = _get_diary_dates(uid)
    return {"uid": uid, "dates": dates, "count": len(dates)}


def _get_diary_dates(uid: str) -> list:
    from .diary import list_dates
    try:
        return list_dates(uid)
    except Exception:
        return []


@web_app.get("/api/diary/{uid}/{date}")
async def read_diary(uid: str, date: str):
    from .diary import read_date
    try:
        content = read_date(uid, date)
        return {"uid": uid, "date": date, "content": content or "(空)"}
    except Exception as e:
        raise HTTPException(500, str(e))


# ── 知识库 ──

def _get_kb_count(uid: str) -> int:
    try:
        from .knowledge_base import get_knowledge_count
        return get_knowledge_count(uid)
    except Exception:
        return 0


@web_app.get("/api/knowledge/{uid}")
async def list_knowledge(uid: str, limit: int = Query(50)):
    from .knowledge_base import list_knowledge as list_kb, get_knowledge_count
    try:
        entries = list_kb(uid, limit=limit)
        count = get_knowledge_count(uid)
        return {"uid": uid, "entries": entries, "count": count}
    except Exception as e:
        raise HTTPException(500, str(e))


@web_app.delete("/api/knowledge/{uid}")
async def delete_knowledge(uid: str, keyword: str = Query(...)):
    from .knowledge_base import delete_knowledge as del_kb
    removed = del_kb(uid, keyword)
    return {"ok": True, "removed": removed}


# ── 配置 ──

_EDITABLE_CONFIG_KEYS = {
    "MAX_CONTEXT", "CONTEXT_TRIM_GAP", "MAX_SHORT_TERM", "MAX_LONG_TERM",
    "MAX_FACTS", "PROACTIVE_MAX_PER_DAY", "PROACTIVE_QUIET_HOURS_START",
    "PROACTIVE_QUIET_HOURS_END", "HUMAN_DELAY_MIN", "HUMAN_DELAY_MAX",
    "BUBBLE_DELAY_MIN", "BUBBLE_DELAY_MAX", "TTS_AUTO_ENABLED",
    "VOICE_ENABLED", "IMAGE_GEN_ENABLED", "WEB_SEARCH_ENABLED",
    "MEMORY_EMBEDDING_ENABLED", "CLAUDE_MEMORY_ENABLED",
    "GROUP_BRAIN_ENABLED", "GROUP_MANAGER_ENABLED",
    "DAILY_BRIEF_ENABLED", "DAILY_BRIEF_HOUR", "DAILY_BRIEF_MINUTE",
    "IMAGE_GEN_DAILY_LIMIT", "IMAGE_GEN_DAILY_LIMIT_CLOSE",
    "IMAGE_GEN_DAILY_LIMIT_OTHER", "TTS_SPEED", "TTS_MAX_CHARS",
    "RECENT_REPLIES_MAX", "COLD_TIER_1", "COLD_TIER_2", "COLD_TIER_3",
    "SUMMARY_TRIGGER_COUNT", "CLOSENESS_PER_MSG", "CLOSENESS_MAX",
    "WEB_PAGE_ENABLED", "DOC_GEN_ENABLED", "MUSIC_ENABLED",
}


@web_app.get("/api/config")
async def get_config():
    from . import config as cfg
    result = {}
    for key in sorted(_EDITABLE_CONFIG_KEYS):
        val = getattr(cfg, key, None)
        result[key] = {
            "value": val,
            "type": type(val).__name__,
        }
    # 特殊项
    result["BOT_NAME"] = {"value": cfg.BOT_NAME, "type": "str"}
    result["MODEL"] = {"value": cfg.MODEL, "type": "str"}
    result["DEEPSEEK_MODEL"] = {"value": getattr(cfg, "DEEPSEEK_MODEL", ""), "type": "str"}

    is_master = getattr(cfg, "MASTER_IDS", set())
    result["MASTER_IDS"] = {"value": list(is_master), "type": "list"}

    return {"config": result, "note": "部分配置需重启生效。标量值可通过 PUT /api/config 修改。"}


@web_app.put("/api/config")
async def update_config(body: dict):
    from . import config as cfg
    changes = {}
    for key, val in body.items():
        if key not in _EDITABLE_CONFIG_KEYS and key not in ("BOT_NAME",):
            continue
        old = getattr(cfg, key, None)
        if old is not None and type(val) != type(old):
            try:
                val = type(old)(val)
            except Exception:
                continue
        if old != val:
            setattr(cfg, key, val)
            changes[key] = {"old": old, "new": val}
    return {"ok": True, "changes": changes}


# ── 群管理配置 ──

@web_app.get("/api/group-config/{gid}")
async def get_group_config(gid: int):
    from .group_manager import load_config as gm_cfg
    cfg = gm_cfg(gid)
    return {"gid": gid, "config": cfg}


@web_app.put("/api/group-config/{gid}")
async def update_group_config(gid: int, body: dict):
    from .group_manager import set_welcome, add_rule, remove_rule
    results = []
    if "welcome_enabled" in body:
        set_welcome(gid, enabled=body["welcome_enabled"],
                     message=body.get("welcome_message", ""))
        results.append("welcome updated")
    if "add_rule" in body:
        rule = body["add_rule"]
        add_rule(gid, rule.get("keyword", ""), rule.get("reply", ""))
        results.append("rule added")
    if "delete_rule" in body:
        remove_rule(gid, body["delete_rule"])
        results.append("rule deleted")
    return {"ok": True, "results": results}


# ── 搜索用户 ──

@web_app.get("/api/search/users")
async def search_users(q: str = Query("", description="搜索用户名或QQ号")):
    users = _get_all_users()
    results = []
    q_lower = q.lower()
    for u in users.values():
        if q_lower in u["name"].lower() or q_lower in u["uid"]:
            results.append(u)
    return {"results": results, "query": q}


# ── 情绪追踪 ──

@web_app.get("/api/emotion/{uid}")
async def get_emotion_trend(uid: str):
    try:
        from .emotion import emotion_tracker
        trend = emotion_tracker.get_trend(uid)
        history = emotion_tracker.get_history(uid, limit=20) if hasattr(emotion_tracker, "get_history") else []
        return {"uid": uid, "trend": trend, "history": history}
    except Exception as e:
        raise HTTPException(500, str(e))


# ══════════════════════════════════════
#  运行时配置 API
# ══════════════════════════════════════

@web_app.get("/api/runtime-config")
async def get_runtime_config():
    from .runtime_config import load_config
    return load_config()


@web_app.put("/api/runtime-config")
async def update_runtime_config(data: dict):
    from .runtime_config import save_config, load_config
    current = load_config()
    _deep_update(current, data)
    if save_config(current):
        log.info("[Web面板] 运行时配置已更新")
        return {"ok": True}
    raise HTTPException(500, "保存失败")


@web_app.get("/api/runtime-config/default")
async def get_default_config():
    from .runtime_config import _default_config
    return _default_config()


# ══════════════════════════════════════
#  自我记忆 API
# ══════════════════════════════════════

@web_app.get("/api/self-memory")
async def get_self_memory():
    """获取完整的自我记忆数据。"""
    try:
        from .self_memory import load_self_memory, get_self_memory_stats
        data = load_self_memory()
        stats = get_self_memory_stats()
        return {"data": data, "stats": stats}
    except Exception as e:
        raise HTTPException(500, str(e))


@web_app.put("/api/self-memory")
async def update_self_memory(update: dict):
    """编辑/删除自我记忆条目。"""
    try:
        from .self_memory import load_self_memory, save_self_memory
        data = load_self_memory()
        action = update.get("action", "")
        entry_id = update.get("id", "")
        category = update.get("category", "")

        if action == "delete":
            _remove_self_entry(data, entry_id, category)
        elif action == "edit":
            new_content = update.get("content", "")
            _edit_self_entry(data, entry_id, category, new_content)
        elif action == "add":
            from .self_memory import write_self_memory
            candidates = [{
                "category": update.get("category", "experiences"),
                "content": update.get("content", ""),
                "confidence": update.get("confidence", 0.7),
                "is_permanent": update.get("is_permanent", True),
            }]
            write_self_memory(candidates, uid="web_admin")

        save_self_memory(data)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


@web_app.post("/api/self-memory/consolidate")
async def trigger_self_consolidation():
    """手动触发自我记忆整理。"""
    try:
        from .self_memory import consolidate_self_memory
        import asyncio
        asyncio.create_task(consolidate_self_memory())
        return {"ok": True, "msg": "整理任务已启动"}
    except Exception as e:
        raise HTTPException(500, str(e))


def _remove_self_entry(data: dict, entry_id: str, category: str):
    """从自我记忆中删除条目。"""
    if category.startswith("identity."):
        subkey = category.split(".")[1]
        lst = data.get("identity", {}).get(subkey, [])
        data["identity"][subkey] = [e for e in lst if e.get("id") != entry_id]
        return
    lst = data.get(category, [])
    data[category] = [e for e in lst if e.get("id") != entry_id]


def _edit_self_entry(data: dict, entry_id: str, category: str, new_content: str):
    """编辑自我记忆条目。"""
    entries = []
    if category.startswith("identity."):
        subkey = category.split(".")[1]
        entries = data.get("identity", {}).get(subkey, [])
    else:
        entries = data.get(category, [])
    for e in entries:
        if e.get("id") == entry_id:
            e["content"] = new_content
            e["last_confirmed"] = __import__('datetime').datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            break


# ══════════════════════════════════════
#  用户整理档案 API
# ══════════════════════════════════════

@web_app.get("/api/users/{uid}/consolidated")
async def get_user_consolidated(uid: str):
    """获取用户 LLM 整理档案。"""
    try:
        from .memory import _load_user
        data = _load_user(uid)
        if not data:
            raise HTTPException(404, "用户不存在")
        return {
            "uid": uid,
            "name": data.get("name", uid),
            "consolidated_profile": data.get("consolidated_profile", {}),
            "consolidation_meta": data.get("consolidation_meta", {}),
            "fact_count": len(data.get("facts", [])),
            "long_term_count": len(data.get("long_term", [])),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@web_app.post("/api/users/{uid}/consolidate")
async def trigger_user_consolidation(uid: str):
    """手动触发用户记忆整理。"""
    try:
        from .memory import consolidate_user_memory
        import asyncio
        asyncio.create_task(consolidate_user_memory(uid))
        return {"ok": True, "msg": f"用户 {uid} 整理任务已启动"}
    except Exception as e:
        raise HTTPException(500, str(e))


# ══════════════════════════════════════
#  用户记忆详细 API（查看/编辑）
# ══════════════════════════════════════

@web_app.get("/api/users/{uid}/memory-detail")
async def get_user_memory_detail(uid: str):
    """获取用户记忆详情（facts + long_term + short_term）。"""
    try:
        from .memory import _load_user
        data = _load_user(uid)
        if not data:
            raise HTTPException(404, "用户不存在")
        return {
            "uid": uid,
            "name": data.get("name", uid),
            "facts": data.get("facts", []),
            "long_term": data.get("long_term", []),
            "short_term": data.get("short_term", []),
            "profile": data.get("profile", {}),
            "relationship": data.get("relationship", {}),
            "profile_habits": data.get("profile_habits", {}),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@web_app.put("/api/users/{uid}/memory-detail")
async def update_user_memory(uid: str, update: dict):
    """编辑/删除用户记忆条目。"""
    try:
        from .memory import _load_user, _save_user
        data = _load_user(uid)
        if not data:
            raise HTTPException(404, "用户不存在")
        action = update.get("action", "")
        entry_id = update.get("id", "")
        source = update.get("source", "facts")  # facts/long_term/short_term

        if action == "delete" and entry_id:
            lst = data.get(source, [])
            data[source] = [e for e in lst if e.get("id") != entry_id]
        elif action == "edit" and entry_id:
            new_content = update.get("content", "")
            for e in data.get(source, []):
                if e.get("id") == entry_id:
                    e["content"] = new_content
                    break

        _save_user(data)
        return {"ok": True}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


# ── 工具函数 ──

def _deep_update(target: dict, source: dict):
    """递归 merge dict。"""
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value


# ════════════════════════════════════════════
#  挂载到 NoneBot
# ════════════════════════════════════════════

def setup_web_ui():
    """在 NoneBot 启动后调用，将 web_app 挂载到主 FastAPI app 上。"""
    try:
        nb_app = _get_nb_app()
        nb_app.mount("/web", web_app)
        log.info("[Web面板] 管理面板已挂载到 /web")
    except Exception as e:
        log.warning(f"[Web面板] 挂载失败（可能尚未启动）: {e}")
