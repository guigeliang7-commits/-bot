"""小安网页解析 + 截屏模块"""

import re
import os
import asyncio
import tempfile
from typing import Optional, Tuple

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("web_page")

try:
    from .config import ds_client, DEEPSEEK_MODEL
except (ImportError, SystemError):
    ds_client = None
    DEEPSEEK_MODEL = ""


# ═══════════════ 配置 ═══════════════

WEB_PAGE_ENABLED = True
WEB_PAGE_SCREENSHOT_TIMEOUT = 30000
WEB_PAGE_MAX_TEXT = 2000
WEB_PAGE_DIR = os.path.join(tempfile.gettempdir(), "xiaooan_pages")
os.makedirs(WEB_PAGE_DIR, exist_ok=True)


# ═══════════════ 触发检测 ═══════════════

_URL_PATTERN = re.compile(
    r'(https?://[^\s<>"{}|\\^`\[\]]+)',
    re.IGNORECASE,
)

_PAGE_REQUEST = re.compile(
    r'(?:帮我看|打开|看一下|截图|截个图|网页截图|'
    r'这个链接|这个网页|这个页面|帮我打开|'
    r'看这个|帮我截图|网页内容|帮我总结|'
    r'什么内容|讲了什么|说了什么|写了什么)',
    re.IGNORECASE,
)


def detect_url(text: str) -> Optional[str]:
    """从文本中提取第一个 URL。"""
    m = _URL_PATTERN.search(text)
    if m:
        url = m.group(1).rstrip('.,;:!?。，；：！？')
        return url
    return None


def detect_page_request(text: str) -> bool:
    """检测用户是否想要解析/截屏网页。"""
    if not WEB_PAGE_ENABLED:
        return False
    return bool(_PAGE_REQUEST.search(text))


def should_process_url(text: str) -> Optional[str]:
    """
    综合判断：是否应该处理 URL。
    返回 URL 或 None。
    """
    url = detect_url(text)
    if not url:
        return None
    if detect_page_request(text):
        return url
    return None


# ═══════════════ 页面截屏 + 文本提取 ═══════════════

async def capture_page(url: str, timeout: int = None) -> Optional[Tuple[str, str]]:
    """
    使用 Playwright 渲染页面并截屏。
    返回 (screenshot_path, extracted_text) 或 None。
    """
    if timeout is None:
        timeout = WEB_PAGE_SCREENSHOT_TIMEOUT

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        log.error("[网页] playwright 未安装，请 pip install playwright && playwright install chromium")
        return None

    screenshot_path = os.path.join(WEB_PAGE_DIR, f"page_{id(url) % 100000}.png")

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 1280, "height": 720})

            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            await asyncio.sleep(1.5)

            await page.screenshot(path=screenshot_path, full_page=False)

            try:
                text = await page.inner_text("body")
                text = re.sub(r'\s+', ' ', text).strip()
                text = text[:WEB_PAGE_MAX_TEXT]
            except Exception:
                text = ""

            await browser.close()

        if os.path.exists(screenshot_path):
            return (screenshot_path, text)
        return None

    except Exception as e:
        log.warning(f"[网页] 截屏失败: {type(e).__name__}: {e}")
        return None


# ═══════════════ 页面摘要 ═══════════════

async def summarize_page(text: str, url: str) -> str:
    """用 LLM 摘要页面内容。"""
    if not text or not ds_client:
        return ""

    try:
        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{
                    "role": "user",
                    "content": (
                        f"以下是网页 {url} 的文本内容，请用 150 字以内总结要点。"
                        f"用自然口语化的方式。如果内容无意义就说看不出什么。\n\n{text[:1500]}"
                    )
                }],
                max_tokens=250,
                temperature=0.3,
            ),
            timeout=15.0,
        )
        return (r.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"[网页] 摘要失败: {e}")
        return ""


# ═══════════════ 完整流程 ═══════════════

async def execute_webpage_flow(bot, text: str, is_group: bool, gid: int, uid: int, mid: int) -> Optional[str]:
    """
    完整网页处理流程。
    返回回复文本，或 None 表示不需要处理。
    """
    url = should_process_url(text)
    if not url:
        return None

    log.info(f"[网页] 开始处理: {url}")

    result = await capture_page(url)
    if not result:
        return f"打开 {url} 失败了，可能是网络问题或页面加载太慢。"

    screenshot_path, page_text = result

    try:
        from nonebot.adapters.onebot.v11 import MessageSegment as MS

        img_msg = MS.image(f"file://{screenshot_path}")
        if is_group and gid:
            await bot.send_group_msg(group_id=gid, message=img_msg)
        else:
            await bot.send_private_msg(user_id=uid, message=img_msg)
    except Exception as e:
        log.warning(f"[网页] 截图发送失败: {e}")

    if page_text:
        summary = await summarize_page(page_text, url)
        if summary:
            return summary
        return f"页面已截图。内容较多，主要是关于：{page_text[:100]}..."

    return "截图已发送，但没能提取到文字内容。"
