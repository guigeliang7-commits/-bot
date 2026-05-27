"""
小安知识库 + 本地搜索 v1.0
========================
用户教 bot 事实 → 精确存储 → 语义/关键词检索。

特性：
  ① 用户主动教学："小安记住 xxx"
  ② 精确 QA：问之前教过的内容，直接回答
  ③ 知识不衰减（和普通记忆区分）
  ④ 关键词 + embedding 双重搜索
  ⑤ 知识管理：列出、删除、更新
  ⑥ 搜索范围：知识库 + 事实记忆 + 聊天摘要 + 时间线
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
    log = logging.getLogger("knowledge_base")

# ── 存储路径 ──
KB_DIR = os.path.join("memory_data", "knowledge")
_lock = threading.RLock()


def _ensure_dirs():
    os.makedirs(KB_DIR, exist_ok=True)


def _kb_path(uid: str) -> str:
    return os.path.join(KB_DIR, f"{uid}.json")


def _load_kb(uid: str) -> dict:
    """加载用户知识库。"""
    _ensure_dirs()
    path = _kb_path(uid)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"entries": [], "updated_at": ""}


def _save_kb(uid: str, data: dict):
    """原子写回。"""
    _ensure_dirs()
    data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    path = _kb_path(uid)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as e:
        log.warning(f"[知识库] 写入失败 {uid}: {e}")


# ── 教学意图识别 ──

_TEACH_PATTERNS = [
    re.compile(r'(?:小安[，,]?)?记住[：:]\s*(.+)', re.IGNORECASE),
    re.compile(r'(?:小安[，,]?)?帮我记(?:一下|住)?[：:，,\s]*(.+)', re.IGNORECASE),
    re.compile(r'记(?:一)?条[：:，,\s]*(.+)', re.IGNORECASE),
    re.compile(r'^(?:小安[，,]?)?(?:记下|记好)[：:，,\s]*(.+)', re.IGNORECASE),
]

_QUERY_PATTERNS = [
    re.compile(r'(?:我(?:之前|上次)?(?:说|告诉)(?:过)?你?的?)(.+?)(?:是(?:什么|多少|谁|哪)|叫什么|是多少)', re.IGNORECASE),
    re.compile(r'(?:你记得|你还记得)(?:我(?:说|告诉)(?:过)?)?(.+?)(?:吗|吧|不)'),
    re.compile(r'(?:我之前(?:说|告诉)的)(.+?)(?:是什么|是啥)'),
    re.compile(r'查(?:一下|一)?(?:我(?:之前)?(?:说|记)的)?(.+)', re.IGNORECASE),
]

_KB_COMMANDS = re.compile(r'^(?:我的知识|知识库|我教过|我记了)(?:什么|哪些|多少)', re.IGNORECASE)


def detect_teach_intent(text: str) -> Optional[str]:
    """检测是否为教学意图，返回要记住的内容。"""
    for pat in _TEACH_PATTERNS:
        m = pat.search(text)
        if m:
            content = m.group(1).strip()
            if len(content) >= 2:
                return content
    return None


def detect_query_intent(text: str) -> Optional[str]:
    """检测是否为查询自己教过的知识的意图，返回查询关键词。"""
    for pat in _QUERY_PATTERNS:
        m = pat.search(text)
        if m:
            query = m.group(1).strip()
            if len(query) >= 1:
                return query
    return None


def is_kb_list_request(text: str) -> bool:
    """是否请求列出知识库。"""
    return bool(_KB_COMMANDS.search(text.strip()))


# ── CRUD ──

def add_knowledge(uid: str, content: str, category: str = "general",
                  source: str = "user_taught") -> dict:
    """添加一条知识。"""
    with _lock:
        kb = _load_kb(uid)
        entry = {
            "id": f"kb_{int(time.time() * 1000)}",
            "content": content,
            "category": category,
            "keywords": _extract_keywords(content),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
        }
        kb["entries"].append(entry)
        _save_kb(uid, kb)
        log.info(f"[知识库] {uid} 添加: {content[:60]}")
        return entry


def delete_knowledge(uid: str, keyword: str) -> int:
    """按关键词删除知识，返回删除条数。"""
    with _lock:
        kb = _load_kb(uid)
        before = len(kb["entries"])
        kb["entries"] = [
            e for e in kb["entries"]
            if keyword.lower() not in e.get("content", "").lower()
            and keyword.lower() not in " ".join(e.get("keywords", [])).lower()
        ]
        removed = before - len(kb["entries"])
        if removed:
            _save_kb(uid, kb)
        return removed


def list_knowledge(uid: str, limit: int = 20) -> List[dict]:
    """列出用户的知识条目。"""
    kb = _load_kb(uid)
    entries = kb["entries"]
    entries.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return entries[:limit]


def get_knowledge_count(uid: str) -> int:
    return len(_load_kb(uid).get("entries", []))


# ── 搜索 ──

def _extract_keywords(text: str) -> List[str]:
    """提取中文关键词（2-4字）。"""
    chinese = re.findall(r'[一-鿿]{2,6}', text)
    stop = frozenset({
        "这个", "那个", "什么", "怎么", "为什么", "可以", "还是",
        "不是", "没有", "因为", "所以", "然后", "就是",
    })
    return list(dict.fromkeys(w for w in chinese if w not in stop))[:8]


def search_knowledge(uid: str, query: str, limit: int = 8) -> List[dict]:
    """在知识库中搜索（关键词 + 可选 embedding）。"""
    kb = _load_kb(uid)
    entries = kb["entries"]
    if not entries:
        return []

    keywords = _extract_keywords(query)
    if not keywords:
        return entries[-limit:][::-1]

    scored = []
    for e in entries:
        content = e.get("content", "")
        ekw = e.get("keywords", [])
        # 关键词匹配分
        score = sum(1 for kw in keywords if kw in content)
        score += sum(1 for kw in keywords if kw in " ".join(ekw))
        if score > 0:
            scored.append((score, e))

    scored.sort(key=lambda x: x[0], reverse=True)
    results = [item[1] for item in scored[:limit]]

    # embedding 重排序（如可用）
    if len(results) > 2:
        try:
            from .memory_router import _embed, _cosine_similarity, _build_memory_text
            query_vec = _embed(query)
            if query_vec:
                reranked = []
                for e in results:
                    e_text = _build_memory_text(e)
                    e_vec = _embed(e_text)
                    if e_vec:
                        sim = _cosine_similarity(query_vec, e_vec)
                        reranked.append((sim * 0.6 + 0.4, e))
                    else:
                        # 无法获取向量，保底
                        reranked.append((0.4, e))
                reranked.sort(key=lambda x: x[0], reverse=True)
                results = [item[1] for item in reranked[:limit]]
        except Exception:
            pass

    return results


# ── 跨源搜索（知识库 + 记忆 + 聊天） ──

def local_search(uid: str, query: str, limit: int = 10) -> dict:
    """
    本地综合搜索。
    返回 {"knowledge": [...], "facts": [...], "summaries": [...], "total": N}
    """
    result = {"knowledge": [], "facts": [], "summaries": [], "total": 0}

    # 1) 知识库
    kb_results = search_knowledge(uid, query, limit=6)
    result["knowledge"] = [{"content": e["content"][:120],
                            "category": e.get("category", ""),
                            "created": e.get("created_at", "")[:10]}
                           for e in kb_results]

    # 2) 事实记忆
    try:
        from .memory import get_user_facts
        facts = get_user_facts(uid, limit=20)
        keywords = _extract_keywords(query)
        if keywords:
            scored = []
            for f in facts:
                content = f.get("content", "")
                s = sum(1 for kw in keywords if kw in content)
                if s > 0:
                    scored.append((s, f))
            scored.sort(key=lambda x: x[0], reverse=True)
            result["facts"] = [{"content": item[1].get("content", "")[:120],
                               "category": item[1].get("category", ""),
                               "verified": item[1].get("verified", False)}
                              for item in scored[:6]]
    except Exception:
        pass

    # 3) 聊天摘要
    try:
        from .memory import _load_user
        data = _load_user(uid)
        summaries = data.get("conversation_summaries", []) if data else []
        keywords = _extract_keywords(query)
        if keywords and summaries:
            scored = []
            for s in summaries:
                text = s.get("summary", "") + " " + s.get("topic", "")
                score = sum(1 for kw in keywords if kw in text)
                if score > 0:
                    scored.append((score, s))
            scored.sort(key=lambda x: x[0], reverse=True)
            result["summaries"] = [{"topic": item[1].get("topic", ""),
                                   "summary": item[1].get("summary", "")[:120],
                                   "date": item[1].get("date", "")}
                                  for item in scored[:5]]
    except Exception:
        pass

    result["total"] = len(result["knowledge"]) + len(result["facts"]) + len(result["summaries"])
    return result


def format_search_results(results: dict, query: str) -> str:
    """将搜索结果格式化为可读文本。"""
    if results["total"] == 0:
        return f"没有找到和「{query}」相关的本地信息~"

    lines = [f"搜索「{query}」的结果：\n"]
    idx = 1

    if results["knowledge"]:
        lines.append("── 知识库 ──")
        for e in results["knowledge"][:5]:
            lines.append(f"  {idx}. {e['content']}")
            idx += 1

    if results["facts"]:
        lines.append("── 记忆 ──")
        for e in results["facts"][:5]:
            v = "✓" if e.get("verified") else ""
            lines.append(f"  {idx}. {v} {e['content']}")
            idx += 1

    if results["summaries"]:
        lines.append("── 聊过的话题 ──")
        for e in results["summaries"][:5]:
            lines.append(f"  {idx}. [{e.get('date', '?')}] {e.get('topic', '')} — {e['summary']}")
            idx += 1

    return "\n".join(lines)
