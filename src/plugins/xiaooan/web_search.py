"""小安联网搜索模块"""

import re
import asyncio
from typing import Optional, List, Dict

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("web_search")

try:
    from .config import ds_client, DEEPSEEK_MODEL
except (ImportError, SystemError):
    ds_client = None
    DEEPSEEK_MODEL = ""


# ═══════════════ 配置 ═══════════════

WEB_SEARCH_ENABLED = True
WEB_SEARCH_MAX_RESULTS = 5
WEB_SEARCH_REGION = "cn-zh"


# ═══════════════ 触发检测 ═══════════════

_SEARCH_TRIGGER = re.compile(
    r'(?:帮我查|查一下|搜一下|帮我搜|搜索一下|帮我找|找一下|'
    r'百度一下|谷歌一下|搜一搜|查一查)',
    re.IGNORECASE,
)

_SEARCH_CONTEXT = re.compile(
    r'(?:最新|最近|今天|现在|目前|实时|当前).*(?:消息|新闻|情况|价格|天气|比分|结果)',
    re.IGNORECASE,
)

_QUERY_EXTRACT = re.compile(
    r'(?:帮我查|查一下|搜一下|帮我搜|搜索一下|帮我找|找一下|'
    r'百度一下|谷歌一下|搜一搜|查一查)\s*(.+?)(?:吧|呗|好吗|可以吗|$)',
    re.IGNORECASE,
)


def detect_search_request(text: str) -> Optional[str]:
    """
    检测搜索请求，返回查询词。
    返回 None 表示不是搜索请求。
    返回空字符串表示是搜索请求但查询词不明确（需要追问）。
    """
    if not WEB_SEARCH_ENABLED:
        return None

    text = text.strip()
    if not text:
        return None

    if not _SEARCH_TRIGGER.search(text) and not _SEARCH_CONTEXT.search(text):
        return None

    m = _QUERY_EXTRACT.search(text)
    if m:
        query = m.group(1).strip()
        if len(query) >= 2:
            return query

    if _SEARCH_CONTEXT.search(text):
        clean = re.sub(r'^.*?(?:帮我查|查一下|搜一下|帮我搜|搜索一下|帮我找|找一下)', '', text).strip()
        if len(clean) >= 2:
            return clean
        return text if len(text) >= 4 else ""

    return ""


# ═══════════════ 搜索执行 ═══════════════

async def do_web_search(query: str, max_results: int = None) -> List[Dict]:
    """
    执行 DuckDuckGo 搜索。
    返回 [{title, body, href}, ...]
    """
    if max_results is None:
        max_results = WEB_SEARCH_MAX_RESULTS

    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            log.error("[搜索] ddgs 未安装，请 pip install ddgs")
            return []

    def _sync_search():
        with DDGS() as ddgs:
            raw = ddgs.text(query, region=WEB_SEARCH_REGION, max_results=max_results)
            return [
                {
                    "title": r.get("title", ""),
                    "body": r.get("body", ""),
                    "href": r.get("href", ""),
                }
                for r in raw
            ]

    try:
        return await asyncio.to_thread(_sync_search)
    except Exception as e:
        log.warning(f"[搜索] DuckDuckGo 搜索失败: {type(e).__name__}: {e}")
        return []


# ═══════════════ 结果摘要 ═══════════════

async def summarize_search_results(query: str, results: List[Dict]) -> str:
    """用 LLM 将搜索结果摘要为自然语言。"""
    if not results:
        return f"抱歉，没有搜到关于「{query}」的结果。"

    if not ds_client:
        snippets = "\n".join(f"- {r['title']}: {r['body'][:100]}" for r in results[:3])
        return f"搜索「{query}」的结果：\n{snippets}"

    context = "\n".join(
        f"{i+1}. {r['title']}\n   {r['body'][:150]}\n   来源: {r['href']}"
        for i, r in enumerate(results[:5])
    )

    try:
        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{
                    "role": "user",
                    "content": (
                        f"用户搜索了「{query}」，以下是搜索结果。"
                        f"请用自然口语化的方式总结关键信息，200字以内。"
                        f"如果结果不相关就说没找到有用的。不要编造信息。\n\n{context}"
                    )
                }],
                max_tokens=300,
                temperature=0.3,
            ),
            timeout=15.0,
        )
        summary = (r.choices[0].message.content or "").strip()
        if summary:
            return summary
    except Exception as e:
        log.warning(f"[搜索] 摘要生成失败: {e}")

    snippets = "\n".join(f"• {r['title']}: {r['body'][:80]}" for r in results[:3])
    return f"关于「{query}」我找到了这些：\n{snippets}"


# ═══════════════ 完整流程 ═══════════════

async def execute_search_flow(query: str) -> Optional[str]:
    """
    完整搜索流程：搜索 → 摘要。
    返回回复文本，失败返回 None。
    """
    if not query:
        return None

    try:
        log.info(f"[搜索] 开始搜索: {query}")
        results = await do_web_search(query)
        if not results:
            return f"我搜了一下「{query}」，但没找到什么有用的结果。"
        summary = await summarize_search_results(query, results)
        log.info(f"[搜索] 完成: {query} -> {len(results)}条结果")
        return summary
    except Exception as e:
        log.warning(f"[搜索] 流程失败: {e}")
        return None
