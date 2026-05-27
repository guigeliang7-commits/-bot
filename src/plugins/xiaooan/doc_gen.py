"""小安文档生成模块"""

import re
import os
import asyncio
import tempfile
from typing import Optional, Tuple
from datetime import datetime

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("doc_gen")

try:
    from .config import ds_client, DEEPSEEK_MODEL
except (ImportError, SystemError):
    ds_client = None
    DEEPSEEK_MODEL = ""


# ═══════════════ 配置 ═══════════════

DOC_GEN_ENABLED = True
DOC_GEN_MAX_LENGTH = 5000
DOC_GEN_THRESHOLD = 800
DOC_GEN_DIR = os.path.join(tempfile.gettempdir(), "xiaooan_docs")
os.makedirs(DOC_GEN_DIR, exist_ok=True)


# ═══════════════ 触发检测 ═══════════════

_DOC_TRIGGER = re.compile(
    r'(?:帮我写|写一篇|写个|写一份|帮我起草|起草一份|'
    r'帮我拟|拟一份|生成一份|生成一篇|'
    r'帮我做个|做一份|整理一份|总结一份|'
    r'帮我列|列一份|列个|写一个)',
    re.IGNORECASE,
)

_DOC_TYPES = re.compile(
    r'(文章|报告|计划|方案|总结|论文|简历|合同|'
    r'策划|提纲|大纲|教程|文档|说明书|'
    r'邮件|信|通知|公告|演讲稿|发言稿|'
    r'周报|日报|月报|述职|检讨|申请|'
    r'清单|列表|攻略|指南|笔记)',
    re.IGNORECASE,
)


def detect_doc_request(text: str) -> Optional[str]:
    """
    检测文档生成请求。
    返回文档类型字符串，或 None 表示不是文档请求。
    """
    if not DOC_GEN_ENABLED:
        return None

    text = text.strip()
    if not text or len(text) < 4:
        return None

    if not _DOC_TRIGGER.search(text):
        return None

    m = _DOC_TYPES.search(text)
    if m:
        return m.group(1)

    return None


def should_convert_to_doc(reply: str) -> bool:
    """
    后置检测：回复是否太长应该转为文档。
    """
    if not DOC_GEN_ENABLED:
        return False
    if len(reply) < DOC_GEN_THRESHOLD:
        return False

    headers = len(re.findall(r'^#{1,3}\s', reply, re.MULTILINE))
    numbered = len(re.findall(r'^\d+[.、]\s', reply, re.MULTILINE))

    if headers >= 3:
        return True
    if numbered >= 5:
        return True
    if len(reply) > 1200:
        return True

    return False


# ═══════════════ 文档生成 ═══════════════

async def generate_document(query: str, doc_type: str) -> Tuple[str, str]:
    """
    生成文档内容。
    返回 (content, suggested_filename)
    """
    if not ds_client:
        return ("", "")

    prompt = (
        f"请根据以下要求生成一份{doc_type}。\n"
        f"要求：{query}\n\n"
        f"格式要求：\n"
        f"- 使用 Markdown 格式\n"
        f"- 结构清晰，有标题和分段\n"
        f"- 内容充实具体，不要空泛\n"
        f"- 长度适中（500-3000字）\n"
        f"- 直接输出文档内容，不要加额外说明"
    )

    try:
        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=4000,
                temperature=0.5,
            ),
            timeout=60.0,
        )
        content = (r.choices[0].message.content or "").strip()
        if not content:
            return ("", "")

        if len(content) > DOC_GEN_MAX_LENGTH:
            content = content[:DOC_GEN_MAX_LENGTH]

        ts = datetime.now().strftime("%m%d_%H%M")
        filename = f"{doc_type}_{ts}.md"

        return (content, filename)

    except Exception as e:
        log.warning(f"[文档] 生成失败: {type(e).__name__}: {e}")
        return ("", "")


# ═══════════════ 文件保存与发送 ═══════════════

def save_as_file(content: str, filename: str) -> str:
    """保存内容到临时文件，返回绝对路径。"""
    filepath = os.path.join(DOC_GEN_DIR, filename)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)
    return os.path.abspath(filepath)


async def send_document(bot, filepath: str, filename: str, is_group: bool, gid: int, uid: int) -> bool:
    """通过 OneBot API 发送文件。"""
    try:
        if is_group and gid:
            await bot.call_api(
                "upload_group_file",
                group_id=gid,
                file=filepath,
                name=filename,
            )
        else:
            await bot.call_api(
                "upload_private_file",
                user_id=uid,
                file=filepath,
                name=filename,
            )
        log.info(f"[文档] 发送成功: {filename}")
        return True
    except Exception as e:
        log.warning(f"[文档] 文件发送失败: {type(e).__name__}: {e}")
        return False


# ═══════════════ 完整流程 ═══════════════

async def execute_doc_flow(bot, text: str, is_group: bool, gid: int, uid: int, mid: int) -> Optional[str]:
    """
    完整文档生成流程。
    返回聊天回复文本，或 None 表示不是文档请求。
    """
    doc_type = detect_doc_request(text)
    if doc_type is None:
        return None

    log.info(f"[文档] 开始生成: {doc_type} | 要求: {text[:50]}")

    content, filename = await generate_document(text, doc_type)
    if not content:
        return f"生成{doc_type}失败了，要不你再描述详细一点？"

    filepath = save_as_file(content, filename)
    sent = await send_document(bot, filepath, filename, is_group, gid, uid)

    if sent:
        preview = content[:150].replace("\n", " ")
        return f"已经帮你写好了，文件「{filename}」已发送~\n预览：{preview}..."
    else:
        preview = content[:300]
        return f"文件发送失败，先把内容贴这里：\n\n{preview}\n\n（完整内容较长，建议稍后重试文件发送）"


async def convert_reply_to_doc(bot, reply: str, query: str, is_group: bool, gid: int, uid: int, mid: int) -> Optional[str]:
    """
    后置转换：将过长的回复转为文件发送。
    返回替代的短回复文本，或 None 表示不需要转换。
    """
    if not should_convert_to_doc(reply):
        return None

    ts = datetime.now().strftime("%m%d_%H%M")
    filename = f"回复_{ts}.md"
    filepath = save_as_file(reply, filename)
    sent = await send_document(bot, filepath, filename, is_group, gid, uid)

    if sent:
        short = reply[:200].replace("\n", " ")
        return f"{short}...\n\n完整内容已发送为文件~"
    else:
        return None
