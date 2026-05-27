"""
小安 AI 生图 v1.0
=================
通过硅基流动的图片生成模型，自然语言触发。

触发词：画 / 生成 / 来张 / 画张 / 帮我画
模型：FLUX.2-pro（默认）、Qwen-Image、Z-Image-Turbo
"""

import os
import re
import time
import asyncio
import tempfile
from datetime import datetime
from typing import Optional, Tuple

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("image_gen")

# ── 触发模式 ──

_IMAGE_GEN_TRIGGERS = re.compile(
    r'(?:帮我画|帮我生成|帮画|'
    r'画(?:一)?(?:个|张|幅|只|条|头|颗|把|台|辆|份)|'
    r'生成(?:一)?(?:张|个|幅|只|条)?|'
    r'来(?:一)?(?:张|个|幅|只)|画张|'
    r'给我画|给我生成|'
    r'我要(?:一)?(?:张|个|幅|只|条)|'
    r'做(?:一)?(?:张|个|幅|只)|'
    r'能不能.{0,3}(?:画|生成)|'
    r'根据.{0,5}(?:画|生成|做)|参考.{0,5}(?:画|生成))'
    r'\s*(.+)',
    re.IGNORECASE,
)

_IMAGE_GEN_SIMPLE = re.compile(
    r'^(?:画|画个|画张|画只|画一条|生成|帮我画|给我画)(.+)$',
    re.IGNORECASE,
)

# 提示词末尾需要清理的杂词
_PROMPT_CLEAN_TAIL = re.compile(
    r'[吧呗哇呀啊啦呢吗哦哈嘿呵]+$|'
    r'(?:谢谢|多谢|拜托|麻烦了|辛苦|感谢|3Q|thx|thanks)$',
    re.IGNORECASE,
)

# ── 可选模型 ──

IMAGE_MODELS = {
    "qwen": "Qwen/Qwen-Image",
}


def detect_image_gen_request(text: str) -> Optional[str]:
    """
    检测是否为生图请求，返回提取的 prompt。
    返回 None 表示不是生图请求。
    """
    if not text:
        return None

    m = _IMAGE_GEN_TRIGGERS.search(text)
    if m:
        prompt = m.group(1).strip()
        prompt = _PROMPT_CLEAN_TAIL.sub('', prompt).strip()
        prompt = prompt.strip().rstrip('。！？!?，,；;：:、 ')
        if len(prompt) >= 1:
            return prompt

    m = _IMAGE_GEN_SIMPLE.match(text.strip())
    if m:
        prompt = m.group(1).strip()
        prompt = _PROMPT_CLEAN_TAIL.sub('', prompt).strip()
        prompt = prompt.strip().rstrip('。！？!?，,；;：:、 ')
        if len(prompt) >= 1:
            return prompt

    return None


def pick_model(text: str) -> str:
    return "gpt-image-2-4k"


async def generate_image(prompt: str, model: str = None,
                         size: str = "1024x1024",
                         ref_urls: list = None) -> Optional[Tuple[str, bytes]]:
    """
    调用生图 API（OpenAI 兼容接口），504/524时自动重试。
    支持参考图：传入 ref_urls 图片URL列表，无数量限制。
    返回 (本地临时文件路径, 图片数据) 或 None。
    """
    try:
        from .config import IMAGE_GEN_API_KEY, IMAGE_GEN_BASE_URL, IMAGE_GEN_DEFAULT_MODEL

        if not IMAGE_GEN_API_KEY:
            log.warning("[生图] 无 API Key")
            return None

        model = model or IMAGE_GEN_DEFAULT_MODEL
        ref_urls = ref_urls or []

        # 下载参考图并转 base64
        ref_b64_list = []
        if ref_urls:
            log.info(f"[生图] 收到{len(ref_urls)}张参考图")
            import httpx
            async with httpx.AsyncClient(timeout=30) as dl:
                for i, url in enumerate(ref_urls):
                    try:
                        r = await dl.get(url)
                        if r.status_code == 200:
                            import base64
                            b64 = base64.b64encode(r.content).decode("ascii")
                            ref_b64_list.append(b64)
                            log.info(f"[生图] 参考图{i+1}下载成功 size={len(r.content)}")
                    except Exception as e:
                        log.warning(f"[生图] 参考图{i+1}下载失败: {e}")

        import httpx
        for attempt in range(3):
            async with httpx.AsyncClient(timeout=180) as client:
                # 构建请求体
                body = {
                    "model": model,
                    "prompt": prompt,
                    "n": 1,
                    "size": size,
                }
                # 有参考图时追加
                if ref_b64_list:
                    body["image"] = ref_b64_list[0] if len(ref_b64_list) == 1 else ref_b64_list
                    body["reference_images"] = ref_b64_list

                resp = await client.post(
                    f"{IMAGE_GEN_BASE_URL}/v1/images/generations",
                    headers={
                        "Authorization": f"Bearer {IMAGE_GEN_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )

            if resp.status_code == 200:
                data = resp.json()
                # OpenAI 格式: {"data": [{"url": "...", "b64_json": "..."}]}
                images = data.get("data", []) or data.get("images", [])
                if images:
                    img = images[0]
                    image_url = img.get("url", "")

                    if image_url:
                        async with httpx.AsyncClient(timeout=30) as dl:
                            img_resp = await dl.get(image_url)
                            if img_resp.status_code == 200:
                                img_data = img_resp.content
                                tmp = tempfile.NamedTemporaryFile(
                                    delete=False, suffix=".png"
                                )
                                tmp.write(img_data)
                                tmp.close()
                                log.info(f"[生图] 成功: {prompt[:50]} → {tmp.name}")
                                return (tmp.name, img_data)
                            else:
                                log.warning(f"[生图] 下载失败 HTTP {img_resp.status_code}")

                    b64 = img.get("b64_json", "")
                    if b64:
                        import base64
                        img_data = base64.b64decode(b64)
                        tmp = tempfile.NamedTemporaryFile(
                            delete=False, suffix=".png"
                        )
                        tmp.write(img_data)
                        tmp.close()
                        return (tmp.name, img_data)

                log.warning(f"[生图] 响应中无图片: {str(data)[:200]}")
                return None
            elif resp.status_code in (504, 524):
                if attempt < 2:
                    wait = (attempt + 1) * 5
                    log.info(f"[生图] {resp.status_code} 超时，第{attempt+1}次重试，等{wait}秒...")
                    await asyncio.sleep(wait)
                    continue
                log.warning(f"[生图] {resp.status_code} 超时，3次后放弃")
                return None
            else:
                log.warning(f"[生图] API 失败 HTTP {resp.status_code}: {resp.text[:300]}")
                return None

        return None  # 3次都失败

    except httpx.TimeoutException:
        log.warning(f"[生图] 客户端超时（已等180秒）")
        return None
    except Exception as e:
        log.warning(f"[生图] 异常: {e}")
        return None


# ── 每日限额（控制成本） ──

_daily_gen_count: dict = {}
_DAILY_GEN_LIMIT_MINE = 5        # master 每日限额
_DAILY_GEN_LIMIT_CLOSE = 2       # 熟人每日限额
_DAILY_GEN_LIMIT_OTHER = 1       # 其他人每日限额


def check_daily_limit(uid: str, rel_level: str = "stranger") -> bool:
    """无限额度，永远返回 True。"""
    return True


def record_gen_usage(uid: str):
    """记录一次生图使用。"""
    today = datetime.now().strftime("%Y-%m-%d")
    key = f"{uid}_{today}"
    _daily_gen_count[key] = _daily_gen_count.get(key, 0) + 1
