"""
小安独立管理面板
===============
不依赖 bot 运行，独立启动。可开关 bot、管理配置和记忆。

启动方式: python standalone_admin.py
端口: 8090
"""

import os
import sys
import json
import signal
import subprocess
import threading
import time
from pathlib import Path
from datetime import datetime

# ── 项目根目录 ──
PROJECT_DIR = Path(__file__).parent

# ── Web 依赖 ──
try:
    from fastapi import FastAPI, Query, HTTPException
    from fastapi.responses import HTMLResponse, JSONResponse
    import uvicorn
except ImportError:
    print("需要安装: pip install fastapi uvicorn")
    sys.exit(1)

app = FastAPI(title="小安管理面板", version="2.0")

# ── Bot 进程管理 ──
_bot_process: subprocess.Popen | None = None
_bot_lock = threading.RLock()

# nb CLI 路径查找：venv 环境下 shutil.which 可能找不到系统 Python 的 nb
import shutil

def _find_nb():
    """在多个位置搜索 nb/nb.exe（优先当前 Python 环境）。"""
    # 1. 当前 Python 的 Scripts 目录（优先，确保用 venv 的 nb）
    scripts = os.path.join(os.path.dirname(sys.executable), "Scripts")
    for name in ("nb.exe", "nb"):
        p = os.path.join(scripts, name)
        if os.path.isfile(p):
            return p
    # 2. PATH 中找
    p = shutil.which("nb") or shutil.which("nb.exe")
    if p and os.path.isfile(p):
        return p
    # 3. 扫描 PATH 中所有目录
    for d in os.environ.get("PATH", "").split(os.pathsep):
        for name in ("nb.exe", "nb"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    # 4. 尝试用 pip 找到 nb-cli 的安装位置
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "show", "nb-cli"],
            capture_output=True, text=True
        )
        for line in result.stdout.split("\n"):
            if line.startswith("Location:"):
                site_pkg = line.split(":", 1)[1].strip()
                scripts_from_pkg = os.path.join(os.path.dirname(site_pkg), "Scripts")
                for name in ("nb.exe", "nb"):
                    p = os.path.join(scripts_from_pkg, name)
                    if os.path.isfile(p):
                        return p
                break
    except Exception:
        pass
    return None

_nb_path = _find_nb()
BOT_START_CMD = [_nb_path, "run"] if _nb_path else ["nb", "run"]


def get_bot_status() -> dict:
    """获取 bot 运行状态。"""
    with _bot_lock:
        running = _bot_process is not None and _bot_process.poll() is None
        return {
            "running": running,
            "pid": _bot_process.pid if running else None,
            "exit_code": _bot_process.poll() if (_bot_process and not running) else None,
        }


# ══════════════════════════════════════
#  静态文件
# ══════════════════════════════════════

@app.get("/", response_class=HTMLResponse)
async def index():
    """返回管理面板 HTML。"""
    html_path = PROJECT_DIR / "src" / "plugins" / "xiaooan" / "web_ui.html"
    if html_path.exists():
        # 注入独立的 API 前缀
        content = html_path.read_text(encoding="utf-8")
        content = content.replace("const API = '/web/api';", "const API = '/api';")
        return HTMLResponse(content)
    return HTMLResponse("<h1>web_ui.html not found</h1>", status_code=404)


# ══════════════════════════════════════
#  Bot 控制
# ══════════════════════════════════════

@app.get("/api/bot/status")
@app.get("/web/api/bot/status")
async def api_bot_status():
    return get_bot_status()


BOT_PORT = 8080


def _kill_port(port):
    """杀掉占用指定端口的进程。"""
    try:
        result = subprocess.run(["netstat", "-ano"], capture_output=True, text=True)
        for line in result.stdout.split("\n"):
            if f":{port}" in line and "LISTENING" in line:
                parts = line.strip().split()
                pid = parts[-1]
                if pid != "0":
                    subprocess.run(["taskkill", "/PID", pid, "/F"],
                                   capture_output=True, text=True)
    except Exception:
        pass


@app.get("/api/bot/nb-path")
async def api_bot_nb_path():
    """调试用：返回当前找到的 nb 路径。"""
    return {"nb_path": _nb_path, "cmd": BOT_START_CMD, "exists": os.path.isfile(_nb_path) if _nb_path else False}


@app.post("/api/bot/start")
async def api_bot_start():
    global _bot_process
    with _bot_lock:
        status = get_bot_status()
        if status["running"]:
            return {"ok": False, "msg": "Bot 已在运行中", "pid": status["pid"]}

        if not _nb_path or not os.path.isfile(_nb_path):
            return {"ok": False, "msg": f"找不到 nb.exe，搜索路径无结果。请确认 nonebot2 已安装。(当前: {_nb_path})"}

        # 清理 bot 端口（NoneBot 默认 8080）
        _kill_port(BOT_PORT)
        time.sleep(0.5)

        try:
            _bot_process = subprocess.Popen(
                BOT_START_CMD,
                cwd=str(PROJECT_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            threading.Thread(target=_read_bot_log, args=(_bot_process,), daemon=True).start()
            time.sleep(3)
            if _bot_process.poll() is not None:
                output = ""
                try:
                    output = _bot_process.stdout.read(2000) if _bot_process.stdout else ""
                except Exception:
                    pass
                return {"ok": False, "msg": f"Bot 启动失败，退出码: {_bot_process.poll()}", "output": output}
            return {"ok": True, "msg": "Bot 已启动", "pid": _bot_process.pid}
        except Exception as e:
            return {"ok": False, "msg": f"启动异常: {e}"}


@app.post("/api/bot/stop")
async def api_bot_stop():
    global _bot_process
    with _bot_lock:
        if not _bot_process or _bot_process.poll() is not None:
            _bot_process = None
            return {"ok": False, "msg": "Bot 未在运行"}
        try:
            pid = _bot_process.pid
            _bot_process.terminate()
            try:
                _bot_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _bot_process.kill()
                _bot_process.wait()
            _bot_process = None
            return {"ok": True, "msg": f"Bot (PID={pid}) 已停止"}
        except Exception as e:
            return {"ok": False, "msg": str(e)}


@app.post("/api/bot/restart")
async def api_bot_restart():
    stop_result = await api_bot_stop()
    if not stop_result["ok"] and "未在运行" not in stop_result.get("msg", ""):
        time.sleep(1)
    return await api_bot_start()


def _read_bot_log(proc: subprocess.Popen):
    """读取 bot 日志输出。"""
    try:
        for line in proc.stdout:
            line = line.strip()
            if line:
                print(f"[Bot] {line}", flush=True)
    except Exception:
        pass


# ══════════════════════════════════════
#  运行时配置 API
# ══════════════════════════════════════

CONFIG_FILE = PROJECT_DIR / "memory_data" / "runtime_config.json"


def _load_runtime_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return _default_runtime_config()


def _default_runtime_config() -> dict:
    return {
        "version": 1,
        "api": {
            "chat": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "think": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "vision": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "embedding": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "consolidation": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "image_gen": {"api_key": "", "base_url": "", "model": "", "enabled": False},
            "tts": {"api_key": "", "base_url": "", "model": "", "enabled": False},
        },
        "persona": {"enabled": False, "name": "小安", "description": "", "full_prompt": ""},
        "models": {},
        "behavior": {},
    }


@app.get("/api/runtime-config")
async def get_runtime_config():
    return _load_runtime_config()


@app.put("/api/runtime-config")
async def update_runtime_config(data: dict):
    current = _load_runtime_config()
    _deep_update(current, data)
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(CONFIG_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(current, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(CONFIG_FILE))
    return {"ok": True}


# ══════════════════════════════════════
#  自我记忆 API
# ══════════════════════════════════════

SELF_MEM_FILE = PROJECT_DIR / "memory_data" / "self_memory.json"


def _load_self_memory() -> dict:
    if SELF_MEM_FILE.exists():
        try:
            return json.loads(SELF_MEM_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "version": 1, "identity": {"core_facts": [], "physical": [], "age_related": [], "origin": []},
        "experiences": [], "preferences": [], "opinions": [], "relationships_described": [],
        "personal_history": [], "habits": [], "capabilities": [], "daily_states": [],
        "conflict_log": [], "pending_contradiction": None,
        "consolidated_profile": {"narrative": "", "identity_summary": "", "timeline": []},
        "consolidation_meta": {"entries_since_last": 0},
    }


@app.get("/api/self-memory")
async def get_self_memory():
    data = _load_self_memory()
    stats = _compute_self_mem_stats(data)
    return {"data": data, "stats": stats}


@app.put("/api/self-memory")
async def update_self_memory(update: dict):
    data = _load_self_memory()
    action = update.get("action", "")
    entry_id = update.get("id", "")
    category = update.get("category", "")

    if action == "delete":
        _remove_self_entry(data, entry_id, category)
    elif action == "edit":
        _edit_self_entry(data, entry_id, category, update.get("content", ""))
    elif action == "add":
        entry = {
            "id": _gen_id(update.get("content", "")),
            "content": update.get("content", ""),
            "category": category or "experiences",
            "confidence": update.get("confidence", 0.7),
            "first_stated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "last_confirmed": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "confirmed_count": 1,
            "is_permanent": update.get("is_permanent", True),
            "superseded": False,
        }
        _insert_self_entry(data, entry, category)

    _save_self_memory(data)
    return {"ok": True}


def _compute_self_mem_stats(data: dict) -> dict:
    stats = {"total_active": 0, "by_category": {}, "pending_conflicts": 0, "last_updated": data.get("last_updated", "")}
    identity = data.get("identity", {})
    for sub in ("core_facts", "physical", "age_related", "origin"):
        count = len([e for e in identity.get(sub, []) if not e.get("superseded")])
        stats["by_category"][f"identity.{sub}"] = count
        stats["total_active"] += count
    for key in ("experiences", "preferences", "opinions", "habits", "capabilities", "relationships_described", "personal_history", "daily_states"):
        count = len([e for e in data.get(key, []) if not e.get("superseded")])
        stats["by_category"][key] = count
        stats["total_active"] += count
    p = data.get("pending_contradiction")
    if p and not p.get("used"):
        stats["pending_conflicts"] = 1
    return stats


def _remove_self_entry(data: dict, entry_id: str, category: str):
    if category.startswith("identity."):
        sub = category.split(".")[1]
        lst = data.get("identity", {}).get(sub, [])
        data["identity"][sub] = [e for e in lst if e.get("id") != entry_id]
    else:
        data[category] = [e for e in data.get(category, []) if e.get("id") != entry_id]


def _edit_self_entry(data: dict, entry_id: str, category: str, new_content: str):
    entries = []
    if category.startswith("identity."):
        entries = data.get("identity", {}).get(category.split(".")[1], [])
    else:
        entries = data.get(category, [])
    for e in entries:
        if e.get("id") == entry_id:
            e["content"] = new_content
            e["last_confirmed"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _insert_self_entry(data: dict, entry: dict, category: str):
    if category.startswith("identity."):
        sub = category.split(".")[1]
        data.setdefault("identity", {}).setdefault(sub, []).append(entry)
    else:
        data.setdefault(category, []).append(entry)


def _save_self_memory(data: dict):
    data["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    SELF_MEM_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(SELF_MEM_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(SELF_MEM_FILE))


# ══════════════════════════════════════
#  用户记忆 API
# ══════════════════════════════════════

USERS_DIR = PROJECT_DIR / "memory_data" / "users"


@app.get("/api/users/{uid}/memory-detail")
async def get_user_memory_detail(uid: str):
    fp = USERS_DIR / f"{uid}.json"
    if not fp.exists():
        raise HTTPException(404, "用户不存在")
    data = json.loads(fp.read_text(encoding="utf-8"))
    return {
        "uid": uid, "name": data.get("name", uid),
        "facts": data.get("facts", []),
        "long_term": data.get("long_term", []),
        "short_term": data.get("short_term", []),
        "profile": data.get("profile", {}),
        "relationship": data.get("relationship", {}),
        "consolidated_profile": data.get("consolidated_profile", {}),
    }


@app.get("/api/dashboard")
async def api_dashboard():
    # 读取用户数量
    user_count = 0
    if USERS_DIR.exists():
        user_count = len(list(USERS_DIR.glob("*.json")))
    sm = _load_self_memory()
    sm_stats = _compute_self_mem_stats(sm)
    return {
        "stats": {
            "total_msgs": 0, "total_replies": 0, "img_sends": 0,
            "errors": 0, "silences": 0, "think_calls": 0,
            "uptime": "独立面板模式",
        },
        "user_count": user_count,
        "total_facts": sm_stats["total_active"],
        "active_users": 0,
        "active_list": [],
        "mood": {"mood": "独立面板", "style": "bot 状态由面板控制"},
        "voice_off_count": 0,
        "status": get_bot_status(),
    }


# ══════════════════════════════════════
#  用户列表 & 用户详情 API
# ══════════════════════════════════════

RELATION_ORDER = {"special": 0, "intimate": 1, "close_friend": 2, "close": 3, "friend": 4, "familiar": 5, "acquaintance": 6, "stranger": 7}


@app.get("/api/users")
async def api_users(sort_by: str = "interaction_count"):
    """用户列表。"""
    users = []
    if USERS_DIR.exists():
        for fp in sorted(USERS_DIR.glob("*.json")):
            try:
                d = json.loads(fp.read_text(encoding="utf-8"))
                uid = d.get("uid", fp.stem)
                rel = d.get("relationship", {})
                users.append({
                    "uid": uid,
                    "name": d.get("name", uid),
                    "relationship": rel.get("level", "stranger"),
                    "interaction_count": d.get("total_messages", 0),
                    "fact_count": len(d.get("facts", [])),
                    "long_term_count": len(d.get("long_term", [])),
                    "trust_score": rel.get("trust", 0),
                    "emotional_bond": rel.get("closeness", 0),
                    "consecutive_days": len(d.get("emotional_log", [])),
                })
            except Exception:
                pass
    # 排序
    if sort_by == "name":
        users.sort(key=lambda u: u["name"])
    else:
        users.sort(key=lambda u: u.get(sort_by, 0), reverse=True)
    return {"users": users}


@app.get("/api/search/users")
async def api_search_users(q: str = ""):
    """搜索用户。"""
    data = await api_users()
    ql = q.lower()
    results = [u for u in data["users"] if ql in u["name"].lower() or ql in u["uid"]]
    return {"results": results, "query": q}


@app.get("/api/users/{uid}")
async def api_user_detail(uid: str):
    """用户详情。"""
    fp = USERS_DIR / f"{uid}.json"
    if not fp.exists():
        raise HTTPException(404, "用户不存在")
    d = json.loads(fp.read_text(encoding="utf-8"))
    rel = d.get("relationship", {})
    return {
        "uid": uid, "name": d.get("name", uid),
        "profile": d.get("profile", {}),
        "relationship": {
            "level": rel.get("level", "stranger"),
            "closeness": rel.get("closeness", 0),
            "trust": rel.get("trust", 0),
            "interaction_count": d.get("total_messages", 0),
            "first_seen": d.get("first_seen", ""),
            "last_seen": d.get("last_seen", ""),
            "trust_score": rel.get("trust", 0),
            "emotional_bond": rel.get("closeness", 0),
            "consecutive_days": len(d.get("emotional_log", [])),
            "private_chat_count": 0,
            "poke_count": 0,
        },
        "facts": d.get("facts", []),
        "short_term": d.get("short_term", []),
        "long_term_snapshots": d.get("long_term", [])[:20],
        "summaries": d.get("conversation_summaries", [])[:20],
        "diary_dates": [],
        "consolidated_profile": d.get("consolidated_profile", {}),
    }


@app.get("/api/users/{uid}/consolidated")
async def api_user_consolidated(uid: str):
    fp = USERS_DIR / f"{uid}.json"
    if not fp.exists():
        raise HTTPException(404, "用户不存在")
    d = json.loads(fp.read_text(encoding="utf-8"))
    return {
        "uid": uid, "name": d.get("name", uid),
        "consolidated_profile": d.get("consolidated_profile", {}),
        "consolidation_meta": d.get("consolidation_meta", {}),
        "fact_count": len(d.get("facts", [])),
        "long_term_count": len(d.get("long_term", [])),
    }


# ══════════════════════════════════════
#  工具函数
# ══════════════════════════════════════

def _deep_update(target: dict, source: dict):
    for k, v in source.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            _deep_update(target[k], v)
        else:
            target[k] = v


def _gen_id(content: str = "") -> str:
    import hashlib
    raw = f"{content}|{time.time()}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


# ══════════════════════════════════════
#  入口
# ══════════════════════════════════════

if __name__ == "__main__":
    port = 8090
    if "--port" in sys.argv:
        idx = sys.argv.index("--port")
        if idx + 1 < len(sys.argv):
            port = int(sys.argv[idx + 1])

    print("=" * 50)
    print("  小安独立管理面板")
    print(f"  http://localhost:{port}")
    print("=" * 50)
    print()
    print(f"  nb 路径: {_nb_path or '未找到!'}")
    print(f"  启动命令: {BOT_START_CMD}")
    print()
    print("  启动 bot: POST /api/bot/start")
    print("  停止 bot: POST /api/bot/stop")
    print()
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
