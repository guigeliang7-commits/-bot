"""
小安 ↔ Claude 记忆桥接系统 v1.0
==============================
双向互通：bot 能读写 .claude/memory/ 下的 Markdown 记忆文件，
Claude 记忆的 4 种类型纳入 bot 记忆体系，
主人（桂阁 2915272473）的对话自动同步回 Claude 记忆。

设计原则：
  - 所有 public 函数 try/except 保护，不影响聊天主流程
  - 原子写入（.tmp + os.replace）
  - 线程安全（复用 memory._lock）
  - 去重三层：source 标记 + 内容 hash + sync timestamp
"""

import os
import re
import json
import hashlib
import time
from datetime import datetime
from typing import List, Dict, Optional, Tuple

try:
    import yaml
except ImportError:
    yaml = None

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("claude_memory_bridge")

# ╔═══════════════════════════════════════════╗
# ║       第一部分 · 常量与路径                  ║
# ╚═══════════════════════════════════════════╝

CLAUDE_MEMORY_DIR = os.path.join(os.path.expanduser("~"), ".claude", "memory")
CLAUDE_MEMORY_INDEX = os.path.join(CLAUDE_MEMORY_DIR, "MEMORY.md")
MASTER_UID = "2915272473"
MASTER_NAME = "桂阁"

CLAUDE_MEMORY_TYPES = {"user", "feedback", "project", "reference"}


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _short_hash(text: str) -> str:
    """生成 6 位短 hash 用于文件名"""
    return hashlib.md5(text.encode()).hexdigest()[:6]


def _content_key(text: str) -> str:
    """内容归一化键（前 60 字符去空白）"""
    return re.sub(r'\s+', '', text.strip())[:60]


# ╔═══════════════════════════════════════════╗
# ║     第二部分 · YAML Frontmatter 解析        ║
# ╚═══════════════════════════════════════════╝

_FM_RE = re.compile(r'^---\s*\n(.*?)\n---\s*\n?', re.DOTALL)


def _parse_frontmatter(filepath: str) -> Tuple[dict, str]:
    """
    解析 Markdown 文件的 YAML frontmatter。
    返回 (metadata_dict, body_text)。
    容错：yaml 解析失败时用逐行正则回退。
    """
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            raw = f.read()
    except Exception:
        return ({}, "")

    m = _FM_RE.match(raw)
    if not m:
        return ({}, raw.strip())

    fm_text = m.group(1)
    body = raw[m.end():].strip()

    metadata = {}
    if yaml:
        try:
            parsed = yaml.safe_load(fm_text)
            if isinstance(parsed, dict):
                metadata = parsed
        except Exception:
            pass

    if not metadata:
        # 回退：逐行 key: value
        for line in fm_text.split("\n"):
            line = line.strip()
            if ":" in line:
                key, _, val = line.partition(":")
                metadata[key.strip()] = val.strip().strip('"').strip("'")

    return (metadata, body)


def _build_frontmatter(metadata: dict) -> str:
    """序列化 metadata 为 YAML frontmatter 字符串。"""
    if yaml:
        try:
            yaml_str = yaml.safe_dump(
                metadata,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ).strip()
            return f"---\n{yaml_str}\n---\n"
        except Exception:
            pass

    # 回退：手动格式
    lines = ["---"]
    for key, value in metadata.items():
        if isinstance(value, dict):
            lines.append(f"{key}:")
            for sub_k, sub_v in value.items():
                lines.append(f"  {sub_k}: {sub_v}")
        else:
            lines.append(f"{key}: {value}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _extract_description(body: str) -> str:
    """从 body 提取一行描述（用于 MEMORY.md）"""
    if not body:
        return ""
    first_line = body.strip().split("\n")[0].strip()
    return first_line[:120]


# ╔═══════════════════════════════════════════╗
# ║       第三部分 · 文件 I/O（原子写入）         ║
# ╚═══════════════════════════════════════════╝

def _ensure_claude_dir() -> bool:
    """确保 .claude/memory/ 目录存在"""
    try:
        os.makedirs(CLAUDE_MEMORY_DIR, exist_ok=True)
        return True
    except Exception as e:
        log.warning(f"[ClaudeBridge] 无法创建目录 {CLAUDE_MEMORY_DIR}: {e}")
        return False


def _read_claude_memories() -> List[dict]:
    """
    读取所有 .claude/memory/*.md 文件（排除 MEMORY.md）。
    返回 [{"metadata": ..., "body": str, "filename": str}, ...]
    """
    results = []
    if not os.path.isdir(CLAUDE_MEMORY_DIR):
        return results

    try:
        for fname in os.listdir(CLAUDE_MEMORY_DIR):
            if fname == "MEMORY.md" or not fname.endswith(".md"):
                continue
            fpath = os.path.join(CLAUDE_MEMORY_DIR, fname)
            if not os.path.isfile(fpath):
                continue
            metadata, body = _parse_frontmatter(fpath)
            results.append({
                "metadata": metadata,
                "body": body,
                "filename": fname,
                "filepath": fpath,
            })
    except Exception as e:
        log.warning(f"[ClaudeBridge] 读取目录失败: {e}")

    return results


def _write_claude_memory(filename: str, metadata: dict, body: str) -> bool:
    """
    原子写入 Claude 记忆文件。
    先写 .tmp, 再 os.replace（防崩溃损坏）。
    """
    if not _ensure_claude_dir():
        return False

    if not filename.endswith(".md"):
        filename = f"{filename}.md"

    filepath = os.path.join(CLAUDE_MEMORY_DIR, filename)
    frontmatter = _build_frontmatter(metadata)
    content = frontmatter + "\n" + (body or "").strip() + "\n"

    try:
        tmp = filepath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, filepath)
        return True
    except Exception as e:
        log.warning(f"[ClaudeBridge] 写入 {filename} 失败: {e}")
        return False


def _read_memory_index() -> Dict[str, Tuple[str, str]]:
    """
    解析 MEMORY.md 索引文件。
    返回 {filename: (title, description)}
    """
    result = {}
    if not os.path.isfile(CLAUDE_MEMORY_INDEX):
        return result

    try:
        with open(CLAUDE_MEMORY_INDEX, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                m = re.match(r'-\s*\[(.+?)\]\((.+?)\)\s*[—\-]\s*(.*)', line)
                if m:
                    title = m.group(1).strip()
                    fname = m.group(2).strip()
                    desc = m.group(3).strip()
                    result[fname] = (title, desc)
    except Exception as e:
        log.warning(f"[ClaudeBridge] 读取 MEMORY.md 失败: {e}")

    return result


def _update_memory_index(entries: List[Tuple[str, str, str]]):
    """
    重新生成 MEMORY.md 索引。
    entries: [(filename, title, description), ...]
    """
    if not _ensure_claude_dir():
        return

    lines = []
    for fname, title, desc in entries:
        desc_clean = (desc or "").replace("\n", " ").strip()[:150]
        lines.append(f"- [{title}]({fname}) — {desc_clean}")

    content = "\n".join(lines) + "\n"

    try:
        tmp = CLAUDE_MEMORY_INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, CLAUDE_MEMORY_INDEX)
    except Exception as e:
        log.warning(f"[ClaudeBridge] 更新 MEMORY.md 失败: {e}")


def _rebuild_index_from_disk():
    """从磁盘上的 .md 文件重建 MEMORY.md"""
    memories = _read_claude_memories()
    entries = []
    for mem in memories:
        meta = mem.get("metadata", {})
        title = meta.get("name", mem["filename"].replace(".md", ""))
        desc = meta.get("description", "") or _extract_description(mem.get("body", ""))
        entries.append((mem["filename"], title, desc))
    if entries:
        _update_memory_index(entries)
        log.info(f"[ClaudeBridge] 从磁盘重建索引: {len(entries)} 条")


# ╔═══════════════════════════════════════════╗
# ║       第四部分 · 类型映射                    ║
# ╚═══════════════════════════════════════════╝

CLAUDE_TO_BOT_CATEGORY = {
    "user":      "identity",
    "feedback":  "preference",
    "project":   "task",
    "reference": "general",
}

BOT_TO_CLAUDE_TYPE = {
    "identity":     "user",
    "preference":   "user",
    "dislike":      "user",
    "habit":        "user",
    "task":         "project",
    "open_loop":    "project",
    "event":        "project",
    "bot_title":    "feedback",
    "emotion":      "feedback",
    "relationship": "user",
    "important_date": "user",
    "topic":        "reference",
}


def _map_claude_type_to_bot_category(claude_type: str) -> str:
    return CLAUDE_TO_BOT_CATEGORY.get(claude_type, "general")


def _map_bot_type_to_claude(bot_type: str) -> str:
    return BOT_TO_CLAUDE_TYPE.get(bot_type, "user")


def _make_claude_metadata(name_slug: str, description: str, claude_type: str) -> dict:
    return {
        "name": name_slug,
        "description": description,
        "metadata": {
            "node_type": "memory",
            "type": claude_type,
            "source": "xiaooan_bot",
            "synced_at": _now_iso(),
            "originSessionId": "",
        },
    }


# ╔═══════════════════════════════════════════╗
# ║     第五部分 · 读路径：Claude → Bot          ║
# ╚═══════════════════════════════════════════╝

def sync_claude_to_bot() -> dict:
    """
    将 .claude/memory/ 下所有记忆导入主人 (MASTER_UID) 的事实库。
    启动时和定期同步时调用。
    返回 {"synced": N, "files": [...], "errors": [...]}
    """
    try:
        from .memory import _get_or_create_user, add_fact, get_user_facts, _mem_lock
    except (ImportError, SystemError):
        try:
            from memory import _get_or_create_user, add_fact, get_user_facts, _mem_lock
        except ImportError:
            return {"synced": 0, "files": [], "errors": ["memory module not available"]}

    if not _ensure_claude_dir():
        return {"synced": 0, "files": [], "errors": ["directory not accessible"]}

    try:
        _get_or_create_user(MASTER_UID, MASTER_NAME)
        existing_facts = get_user_facts(MASTER_UID, limit=500)
        claude_sourced = [
            f for f in existing_facts
            if f.get("source") == "claude_memory" or f.get("claude_type")
        ]
        known_hashes = {
            _content_key(f.get("content", "")): f
            for f in claude_sourced
        }
    except Exception as e:
        log.warning(f"[ClaudeBridge] 加载已有事实失败: {e}")
        known_hashes = {}

    memories = _read_claude_memories()
    synced = 0
    files_synced = []
    errors = []

    with _mem_lock:
        for mem in memories:
            try:
                meta = mem.get("metadata", {})
                body = mem.get("body", "")
                fname = mem.get("filename", "")

                if not body:
                    continue

                claude_type = meta.get("metadata", {}).get("type", "") if isinstance(meta.get("metadata"), dict) else meta.get("type", "user")
                if claude_type not in CLAUDE_MEMORY_TYPES:
                    claude_type = "user"

                bot_category = _map_claude_type_to_bot_category(claude_type)
                ckey = _content_key(body)

                # 去重：已有相同内容的跳过
                if ckey in known_hashes:
                    existing = known_hashes[ckey]
                    # 更新 last_recalled（标记 alive）
                    continue

                add_fact(
                    MASTER_UID,
                    body[:300],
                    category=bot_category,
                    importance=0.80,
                    source="claude_memory",
                    verified=True,
                    claude_type=claude_type,
                )
                known_hashes[ckey] = {"content": body[:300]}
                synced += 1
                files_synced.append(fname)
            except Exception as e:
                errors.append(f"{mem.get('filename', '?')}: {e}")

    log.info(f"[ClaudeBridge] Claude→Bot 同步完成: {synced} 条, 错误 {len(errors)}")
    return {"synced": synced, "files": files_synced, "errors": errors}


def get_claude_context_for_master() -> str:
    """
    读取所有 Claude 记忆 body，格式化为 LLM 可用的上下文块。
    在构建 system prompt 时调用（仅对主人）。
    返回 "" 如果没有记忆或出错。
    """
    try:
        memories = _read_claude_memories()
        if not memories:
            return ""

        blocks = []
        for mem in memories:
            meta = mem.get("metadata", {})
            body = mem.get("body", "")
            if not body:
                continue

            claude_type = ""
            if isinstance(meta.get("metadata"), dict):
                claude_type = meta["metadata"].get("type", "")
            else:
                claude_type = meta.get("type", "")

            type_label = {
                "user": "关于你", "feedback": "你的偏好",
                "project": "你的项目", "reference": "参考信息",
            }.get(claude_type, "关于你")

            blocks.append(f"[{type_label}] {body}")

        if not blocks:
            return ""

        header = "【关于你的开发者（来自 Claude 记忆系统）】\n"
        return header + "\n".join(blocks)

    except Exception as e:
        log.warning(f"[ClaudeBridge] 获取 Claude 上下文失败: {e}")
        return ""


# ╔═══════════════════════════════════════════╗
# ║     第六部分 · 写路径：Bot → Claude          ║
# ╚═══════════════════════════════════════════╝

def push_to_claude(
    candidate_type: str,
    content: str,
    importance: float = 0.5,
    context: str = "",
) -> bool:
    """
    将一条记忆候选写入 Claude 记忆系统。

    条件：
      - 重要度 >= 阈值
      - 类型可映射
      - 内容非空

    返回是否成功写入。
    """
    try:
        from .config import CLAUDE_SYNC_MIN_IMPORTANCE
    except Exception:
        CLAUDE_SYNC_MIN_IMPORTANCE = 0.6

    if not content or not content.strip():
        return False
    if importance < CLAUDE_SYNC_MIN_IMPORTANCE:
        return False
    if candidate_type not in BOT_TO_CLAUDE_TYPE:
        return False

    claude_type = _map_bot_type_to_claude(candidate_type)
    body = content.strip()
    desc = _extract_description(body)

    # 生成文件名 slug
    name_slug = f"{claude_type}-{_short_hash(body)}"

    # 检查是否已有相似内容（去重）
    existing = _read_claude_memories()
    for mem in existing:
        existing_body = mem.get("body", "")
        if _content_key(body) == _content_key(existing_body):
            # 更新已有文件（更新时间戳）
            meta = mem.get("metadata", {})
            if isinstance(meta.get("metadata"), dict):
                meta["metadata"]["synced_at"] = _now_iso()
            else:
                meta["synced_at"] = _now_iso()
            # 合并描述
            if not meta.get("description"):
                meta["description"] = desc
            _write_claude_memory(mem["filename"], meta, body)
            # 重建索引
            _rebuild_index_from_disk()
            return True

    # 新建文件
    metadata = _make_claude_metadata(name_slug, desc, claude_type)
    success = _write_claude_memory(name_slug, metadata, body)
    if success:
        _rebuild_index_from_disk()
        log.info(f"[ClaudeBridge] Bot→Claude 写入: {name_slug} ({claude_type})")

    return success


def sync_conversation_insight(
    uid: str,
    uname: str,
    user_text: str,
    bot_reply: str,
) -> bool:
    """
    从一轮对话中提取洞察并同步到 Claude 记忆系统。
    仅对主人 (MASTER_UID) 生效。

    这是 handlers.py 的主要调用入口。
    返回是否有任何内容被写入。
    """
    try:
        try:
            from .config import MASTER_ID
        except Exception:
            MASTER_ID = 2915272473

        if str(uid).strip() != str(MASTER_ID):
            return False
        if not user_text or not user_text.strip():
            return False

        written_any = False

        # 尝试使用 memory_extractor 的提取器
        try:
            from .memory_extractor import extract_memory_candidates
            result = extract_memory_candidates(
                uid=str(uid).strip(),
                uname=uname,
                user_text=user_text,
                bot_reply=bot_reply,
                chat_type="private",
            )
            if result.get("should_write") and result.get("candidates"):
                for c in result["candidates"]:
                    ctype = c.get("type", "")
                    content = c.get("content", "")
                    importance = c.get("importance", 0.5)
                    if push_to_claude(ctype, content, importance):
                        written_any = True
        except Exception:
            # 回退：直接从消息文本识别
            written_any |= _fallback_extract_and_push(user_text)

        return written_any

    except Exception as e:
        log.warning(f"[ClaudeBridge] 同步对话洞察失败: {e}")
        return False


def _fallback_extract_and_push(user_text: str) -> bool:
    """简单回退提取——当 memory_extractor 不可用时"""
    written = False
    text = user_text.strip()
    if not text or len(text) < 4:
        return False

    # 简单规则
    if any(kw in text for kw in ("我叫", "我是", "我的名字")):
        m = re.search(r'(?:我叫|我是|我的名字是?)\s*([一-鿿a-zA-Z]{2,8})', text)
        if m:
            written |= push_to_claude("identity",
                f"用户的名字/称呼是{m.group(1).strip()}", 0.9)
    if any(kw in text for kw in ("喜欢", "爱", "偏好")):
        m = re.search(r'我(?:很|非常|比较|有点|一直|超)?(?:喜欢|爱|偏好)(.{1,30})', text)
        if m:
            written |= push_to_claude("preference",
                f"用户喜欢{m.group(1).strip().rstrip('。！，')}", 0.7)
    if any(kw in text for kw in ("不喜欢", "讨厌", "反感")):
        m = re.search(r'我(?:很|非常|比较|有点)?(?:不喜欢|讨厌|反感)(.{1,30})', text)
        if m:
            written |= push_to_claude("dislike",
                f"用户不喜欢{m.group(1).strip().rstrip('。！，')}", 0.7)
    if any(kw in text for kw in ("作业", "比赛", "项目", "考试", "面试", "准备")):
        written |= push_to_claude("task", f"用户提到: {text[:120]}", 0.65)

    return written


# ╔═══════════════════════════════════════════╗
# ║     第七部分 · 管理工具                      ║
# ╚═══════════════════════════════════════════╝

def list_claude_memories() -> List[dict]:
    """列出所有 Claude 记忆条目（供管理命令使用）"""
    try:
        memories = _read_claude_memories()
        result = []
        for mem in memories:
            meta = mem.get("metadata", {})
            claude_type = ""
            if isinstance(meta.get("metadata"), dict):
                claude_type = meta["metadata"].get("type", "user")
            else:
                claude_type = meta.get("type", "user")
            result.append({
                "filename": mem["filename"],
                "type": claude_type,
                "description": meta.get("description", ""),
                "body_preview": (mem.get("body", "") or "")[:80],
            })
        return result
    except Exception as e:
        log.warning(f"[ClaudeBridge] list_claude_memories 失败: {e}")
        return []


def remove_claude_memory(filename: str) -> bool:
    """删除指定 Claude 记忆文件并更新索引"""
    try:
        # 安全检查：只允许删除 .md 文件
        if not filename.endswith(".md") or ".." in filename or "/" in filename or "\\" in filename:
            return False

        filepath = os.path.join(CLAUDE_MEMORY_DIR, filename)
        if not os.path.isfile(filepath):
            return False

        os.remove(filepath)
        _rebuild_index_from_disk()
        log.info(f"[ClaudeBridge] 已删除: {filename}")
        return True
    except Exception as e:
        log.warning(f"[ClaudeBridge] 删除 {filename} 失败: {e}")
        return False


def sync_on_startup() -> dict:
    """
    启动时同步入口（__init__.py 调用）。
    包含目录初始化 + 索引重建 + 记忆导入。
    """
    result = {"synced": 0, "files": [], "errors": []}

    try:
        # 确保目录存在
        if not _ensure_claude_dir():
            result["errors"].append("directory not accessible")
            return result

        # 如果 MEMORY.md 不存在但目录有文件，重建索引
        if not os.path.isfile(CLAUDE_MEMORY_INDEX):
            _rebuild_index_from_disk()

        # 执行同步
        result = sync_claude_to_bot()
        return result
    except Exception as e:
        log.warning(f"[ClaudeBridge] sync_on_startup 失败: {e}")
        result["errors"].append(str(e))
        return result
