"""小安图片系统 v2.0（本地图片 + 看图识别）"""

import re
import os
import json
import base64
import hashlib
import random
import asyncio
import time
from typing import List, Optional, Dict, Tuple
from pathlib import Path

import httpx
from nonebot.adapters.onebot.v11 import Bot, MessageSegment

from .config import sf_client, VMODEL, LOCAL_IMG_DIR, IMG_EXTENSIONS
from .logger import log
from .state import stats

# ── PIL 可选导入 ──
try:
    from PIL import Image as PILImage, UnidentifiedImageError
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False


# ╔═══════════════════════════════════════════╗
# ║       第一部分 · 本地图片                     ║
# ╚═══════════════════════════════════════════╝

def find_local_images(keyword: str) -> List[Path]:
    keyword = keyword.strip()
    if not keyword or not LOCAL_IMG_DIR.exists():
        return []

    candidates = []

    exact_dir = LOCAL_IMG_DIR / keyword
    if exact_dir.is_dir():
        candidates = [
            f for f in exact_dir.iterdir()
            if f.is_file() and f.suffix.lower() in IMG_EXTENSIONS
        ]
        if candidates:
            return candidates

    for d in LOCAL_IMG_DIR.iterdir():
        if d.is_dir() and (keyword in d.name or d.name in keyword):
            files = [
                f for f in d.iterdir()
                if f.is_file() and f.suffix.lower() in IMG_EXTENSIONS
            ]
            candidates.extend(files)

    if not candidates:
        for f in LOCAL_IMG_DIR.rglob("*"):
            if f.is_file() and f.suffix.lower() in IMG_EXTENSIONS:
                if keyword in f.stem:
                    candidates.append(f)

    return candidates


async def send_local_image(bot: Bot, keyword: str,
                           is_group: bool, gid: int, uid: int) -> bool:
    images = find_local_images(keyword)
    if not images:
        log.warning(f"[发图] 本地未找到'{keyword}'相关图片")
        return False

    chosen = random.choice(images)
    try:
        with open(chosen, "rb") as f:
            img_data = f.read()
        b64 = base64.b64encode(img_data).decode()
        img_msg = MessageSegment.image(f"base64://{b64}")
        if is_group:
            await bot.send_group_msg(group_id=gid, message=img_msg)
        else:
            await bot.send_private_msg(user_id=uid, message=img_msg)
        stats["img_sends"] += 1
        log.info(f"[发图成功] '{keyword}' -> {chosen.name}")
        return True
    except Exception as e:
        log.warning(f"[发图失败] {chosen}: {e}")
        return False


def list_image_categories() -> List[str]:
    cats = []
    if not LOCAL_IMG_DIR.exists():
        return cats
    for d in LOCAL_IMG_DIR.iterdir():
        if d.is_dir():
            count = sum(
                1 for f in d.iterdir()
                if f.is_file() and f.suffix.lower() in IMG_EXTENSIONS
            )
            if count > 0:
                cats.append(f"{d.name}({count}张)")
    return cats


# ╔═══════════════════════════════════════════╗
# ║      第二部分 · 图片下载与验证                 ║
# ╚═══════════════════════════════════════════╝

_MIN_IMAGE_SIZE = 2048           # 2KB 以下视为损坏
_MIN_IMAGE_DIM = 150             # 宽或高 < 150px 视为太小
_MAX_DOWNLOAD_SIZE = 20 * 1024 * 1024  # 20MB 上限
_DOWNLOAD_TIMEOUT = 12.0         # 下载超时秒数

# 最近图片缓存：sid → list of dicts
_recent_images: Dict[str, List[dict]] = {}
_MAX_CACHED_PER_SID = 5
_IMAGE_CACHE_TTL = 600  # 10分钟


def inspect_image_file(path: str) -> dict:
    """
    检查图片文件完整性。
    返回详细信息 dict，warning 非空表示有问题但不一定不可用。
    """
    result = {
        "exists": False,
        "file_size": 0,
        "format": "",
        "width": 0,
        "height": 0,
        "sha256": "",
        "valid": False,
        "warning": "",
    }

    try:
        if not path or not os.path.exists(path):
            result["warning"] = "文件不存在"
            return result
        result["exists"] = True

        fsize = os.path.getsize(path)
        result["file_size"] = fsize
        if fsize < _MIN_IMAGE_SIZE:
            result["warning"] = f"文件太小({fsize}B)，可能已损坏或为缩略图"
            return result

        # 计算 sha256
        try:
            with open(path, "rb") as f:
                result["sha256"] = hashlib.sha256(f.read()).hexdigest()
        except Exception:
            pass

        if not _HAS_PIL:
            result["valid"] = True
            result["warning"] = "PIL未安装，无法检查尺寸"
            return result

        try:
            with PILImage.open(path) as img:
                result["format"] = img.format or ""
                result["width"] = img.width
                result["height"] = img.height

                if img.width < _MIN_IMAGE_DIM or img.height < _MIN_IMAGE_DIM:
                    result["warning"] = (
                        f"图片尺寸太小({img.width}x{img.height})，"
                        f"可能无法可靠识别"
                    )
                else:
                    result["valid"] = True
        except UnidentifiedImageError:
            result["warning"] = "PIL无法识别此图片格式"
        except Exception as e:
            result["warning"] = f"PIL打开失败: {e}"

    except Exception as e:
        result["warning"] = f"检查异常: {e}"

    return result


def _sha256_first12(path: str) -> str:
    """取文件 sha256 前12位，用于日志。"""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except Exception:
        return "????????"


async def _download_image(url: str, timeout: float = _DOWNLOAD_TIMEOUT) -> Optional[str]:
    """
    下载图片到本地临时文件。返回本地路径或 None。
    使用 httpx 进行下载，支持重定向。
    """
    try:
        # 清理 URL（有时 OneBot 传的 URL 前后有空格）
        url = url.strip()
        if not url:
            log.warning("[视觉链路] download_failed: url为空")
            return None

        log.info(f"[视觉链路] 开始下载: {url[:80]}...")

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                log.warning(f"[视觉链路] download_failed: HTTP {resp.status_code}")
                return None

            data = resp.content
            if len(data) < _MIN_IMAGE_SIZE:
                log.warning(f"[视觉链路] download_failed: 文件太小({len(data)}B)")
                return None

            if len(data) > _MAX_DOWNLOAD_SIZE:
                log.warning(f"[视觉链路] download_failed: 文件太大({len(data)}B)")
                return None

            # 写入临时文件
            tmp_path = os.path.join(
                LOCAL_IMG_DIR, f"_dl_{int(time.time()*1000)}_{hashlib.md5(url.encode()).hexdigest()[:8]}.tmp"
            )
            with open(tmp_path, "wb") as f:
                f.write(data)

            # 用 PIL 确认有效
            if _HAS_PIL:
                try:
                    with PILImage.open(tmp_path) as img:
                        img.verify()
                    # verify 后需要重新打开
                    with PILImage.open(tmp_path) as img:
                        fmt = (img.format or "jpg").lower()
                except Exception:
                    os.remove(tmp_path)
                    log.warning("[视觉链路] download_failed: PIL无法验证图片")
                    return None

                # 重命名为正确后缀
                final_path = tmp_path.rsplit(".", 1)[0] + "." + fmt
                os.replace(tmp_path, final_path)
                tmp_path = final_path

            log.info(
                f"[视觉链路] 下载成功: {tmp_path} "
                f"size={len(data)} "
                f"sha256={_sha256_first12(tmp_path)}"
            )
            return tmp_path

    except httpx.TimeoutException:
        log.warning("[视觉链路] download_failed: 超时")
        return None
    except Exception as e:
        log.warning(f"[视觉链路] download_failed: {type(e).__name__}: {e}")
        return None


def _image_to_base64_data_uri(path: str) -> Tuple[str, str]:
    """
    将本地图片转成 base64 data URI。
    返回 (data_uri, mime_type)。
    如果失败, 返回 ("", "")。
    """
    try:
        if not os.path.exists(path):
            return ("", "")

        with open(path, "rb") as f:
            data = f.read()

        # 检测格式
        fmt = "jpeg"
        if _HAS_PIL:
            try:
                with PILImage.open(path) as img:
                    fmt = (img.format or "JPEG").lower()
            except Exception:
                pass
        else:
            ext = os.path.splitext(path)[1].lower()
            fmt_map = {".png": "png", ".gif": "gif", ".webp": "webp",
                       ".bmp": "bmp", ".jpg": "jpeg", ".jpeg": "jpeg"}
            fmt = fmt_map.get(ext, "jpeg")

        mime = f"image/{fmt}"
        b64 = base64.b64encode(data).decode("ascii")
        return (f"data:{mime};base64,{b64}", mime)

    except Exception as e:
        log.warning(f"[视觉链路] base64编码失败: {e}")
        return ("", "")


def request_contains_image(messages: list) -> bool:
    """检查请求 payload 中是否真的包含 image_url。"""
    try:
        for msg in messages:
            content = msg.get("content", "")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        return True
        return False
    except Exception:
        return False


# ╔═══════════════════════════════════════════╗
# ║    第三部分 · 图片缓存                        ║
# ╚═══════════════════════════════════════════╝

def _cache_image(sid: str, local_path: str, url: str = "",
                 uid: str = "", gid: Optional[int] = None,
                 msg_id: Optional[int] = None):
    """缓存一张图片到 sid 的最近图片列表。"""
    if not sid or not local_path:
        return

    info = inspect_image_file(local_path)
    entry = {
        "local_path": local_path,
        "url": (url or "")[:80],
        "timestamp": time.time(),
        "width": info["width"],
        "height": info["height"],
        "file_size": info["file_size"],
        "sha256": info["sha256"],
        "uid": str(uid or ""),
        "gid": gid,
        "source_message_id": msg_id,
        "valid": info["valid"] and not info["warning"],
    }

    if sid not in _recent_images:
        _recent_images[sid] = []
    _recent_images[sid].append(entry)
    # 只保留最近 N 张
    _recent_images[sid] = _recent_images[sid][-_MAX_CACHED_PER_SID:]


def get_recent_image(sid: str, uid: str = "") -> Optional[dict]:
    """
    获取最近一张有效图片。
    优先同一 uid；未过期（10分钟内）。
    """
    entries = _recent_images.get(sid, [])
    if not entries:
        return None

    now = time.time()
    # 先找同一 uid 的
    if uid:
        for e in reversed(entries):
            if e.get("uid") == str(uid) and (now - e["timestamp"]) < _IMAGE_CACHE_TTL:
                if e.get("valid"):
                    return e

    # 再找 sid 下最近的
    for e in reversed(entries):
        if (now - e["timestamp"]) < _IMAGE_CACHE_TTL:
            if e.get("valid"):
                return e

    return None


def debug_last_image(sid: str, uid: Optional[str] = None) -> str:
    """调试函数：输出最近图片信息。"""
    entries = _recent_images.get(sid, [])
    if not entries:
        return "该 sid 下没有缓存的图片。\n"

    now = time.time()
    lines = [f"sid={sid} 最近图片 ({len(entries)}张):"]
    for i, e in enumerate(reversed(entries)):
        age = int(now - e.get("timestamp", 0))
        lines.append(
            f"  [{i}] "
            f"path={e.get('local_path', '?')} "
            f"exists={os.path.exists(e.get('local_path', ''))} "
            f"size={e.get('file_size', 0)} "
            f"wxh={e.get('width', 0)}x{e.get('height', 0)} "
            f"sha256={e.get('sha256', '?')[:12]} "
            f"age={age}s "
            f"valid={e.get('valid', False)} "
            f"uid={e.get('uid', '?')}"
        )
    return "\n".join(lines)


# ╔═══════════════════════════════════════════╗
# ║  3.5 · 直接视觉问答判断                      ║
# ╚═══════════════════════════════════════════╝

_DIRECT_VISION_QUESTION_PATTERNS = re.compile(
    r'(?:'
    r'这是什么图像|这是什么图片|这张图是什么|这张图是|'
    r'看得懂这张图|看得懂这图|分析这张图|识别这张图|'
    r'图里是什么|图里面是什么|图片里是什么|'
    r'这是什么|这张呢|这图|这个图|'
    r'刚才那张|上一张|上张图|之前那张|'
    r'看看这张|看看这张图|看看这个图|'
    r'描述这张图|描述下这张|描述一下这张|'
    r'图片内容|图像内容|'
    r'这是啥|这是啥图|这啥图'
    r')',
    re.IGNORECASE,
)


def is_direct_vision_question(text: str) -> bool:
    """判断用户文本是否在问最近图片的内容。"""
    if not text:
        return False
    text = text.strip()
    # 太长的消息通常不是纯图片问题（可能附带其他聊天内容）
    if len(text) > 40:
        return False
    return bool(_DIRECT_VISION_QUESTION_PATTERNS.search(text))


def format_direct_vision_reply(img_json: str) -> str:
    """
    将视觉识别结果直接转成自然语言回复。
    不经过聊天模型二次润色，只做格式化。
    """
    try:
        import json as _json
        data = _json.loads(img_json)
    except Exception:
        return "我这边遇到了一点问题，没法识别这张图。你重新发一下。"

    error = data.get("_error", "")
    desc = data.get("desc", "")
    img_type = data.get("type", "other")

    # ── 错误态 → 明确提示 ──
    if error:
        error_msgs = {
            "download_failed": "我这边没有成功拿到图片，可能是QQ图片链接过期了。你重新发一次原图试试。",
            "file_too_small": "我拿到的图片文件太小，可能是缩略图或已损坏。你发原图试试。",
            "image_too_small": f"我拿到的图片尺寸太小({desc})，无法可靠识别。你发原图试试。",
            "base64_failed": "图片编码出错了，你重新发一下。",
            "request_without_image": "这次请求里没有成功带上图片，我重新试一下。",
            "model_timeout": "视觉模型调用超时了，不是图片的问题。你稍等片刻再试。",
            "model_call_failed": "视觉模型这次调用失败了，不是图片内容的问题。你稍后再试。",
            "file_not_found": "图片文件丢失了，你重新发一下。",
        }
        return error_msgs.get(error, f"图片识别出了点问题。你重新发一下试试。")

    # ── 正常结果 → 自然语言描述 ──
    type_labels = {
        "meme": "表情包", "selfie": "自拍", "screenshot": "截图",
        "pet": "宠物图", "food": "食物图", "scenery": "风景图",
        "anime": "二次元图", "插画": "插画", "角色设定图": "角色设定图",
        "UI界面": "UI界面", "文档": "文档", "实物照片": "实物照片",
        "表情包": "表情包", "other": "图片",
    }
    type_cn = type_labels.get(img_type, img_type)

    if not desc:
        return f"这是一张{type_cn}，但视觉模型没有给出具体描述。"

    return f"这是一张{type_cn}。{desc}"


# ╔═══════════════════════════════════════════╗
# ║   第四部分 · 视觉识别（新版）                  ║
# ╚═══════════════════════════════════════════╝

_VISION_PROMPT = (
    "你正在执行图片识别任务，必须严格基于图片内容回答。\n\n"
    "要求：\n"
    "1. 最重要：区分表情包和有意义图片。\n"
    "   表情包特征：带网络流行文字/梗、搞笑配文、纯用来表达情绪、\n"
    "   没有信息量的随手拍、从网上保存的梗图、二改的搞笑图。\n"
    "   有意义图片：实物照片(能看清内容)、截图(含实质性文字)、\n"
    "   文档/表格、自拍、风景照、作品展示。\n"
    "   → 优先判断为表情包。只有明确不是表情包时才归为其他类型。\n"
    "2. 判断图片类型：表情包 / 实物照片 / 自拍 / 截图 / 文档 / 插画 / 角色设定图 / UI界面 / 其他。\n"
    "3. 描述主要画面内容：主体、颜色、文字、人物/物体、构图。\n"
    "4. 如果是截图，读出关键文字和界面内容。\n"
    "5. 如果图片太小、太糊或确实无法读取，type=表情包，desc=无法可靠识别。\n"
    "6. 如果没有收到图片，直接说\"我没有收到图片内容\"，不要编造。\n"
    "7. 回答要自然，但识别结论必须准确。\n"
    "8. 描述控制在100字以内。\n"
    "9. 对图片类型判断给出置信度（high/medium/low）。不确定时标记为 low。"
)


async def see_image(url: str, sid: str = "", uid: str = "",
                    gid: Optional[int] = None,
                    msg_id: Optional[int] = None) -> str:
    """
    视觉识别主函数（新版）。

    流程：下载 → 验证 → base64 → 调用 VMODEL → 返回识别结果。
    返回 JSON 字符串: {"type": "...", "desc": "...", "mood": "..."}

    出错时返回错误 JSON 而非伪造描述。
    """
    # ── VMODEL 版本检查 ──
    if "Qwen2.5" in VMODEL:
        log.warning(
            "[视觉链路警告] 当前 VMODEL 是旧模型 "
            f"({VMODEL})，建议换成 Qwen/Qwen3-VL-32B-Instruct"
        )

    log.info(
        f"[视觉链路] sid={sid} uid={uid} gid={gid} "
        f"using VMODEL={VMODEL} "
        f"url={url[:80]}..."
    )

    # ── Step 1: 下载图片 ──
    local_path = await _download_image(url)
    if not local_path:
        log.warning("[视觉链路] no_valid_image: 下载失败")
        return json.dumps({
            "type": "error", "desc": "图片下载失败",
            "mood": "neutral", "_error": "download_failed",
        }, ensure_ascii=False)

    # ── Step 2: 检查图片 ──
    info = inspect_image_file(local_path)
    log.info(
        f"[视觉链路] image_path={local_path} "
        f"image_size={info['file_size']} "
        f"image_width={info['width']} "
        f"image_height={info['height']} "
        f"image_format={info['format']} "
        f"image_sha256={info['sha256'][:12]}"
    )

    if not info["exists"]:
        return json.dumps({
            "type": "error", "desc": "图片文件丢失",
            "mood": "neutral", "_error": "file_not_found",
        }, ensure_ascii=False)

    if info["file_size"] < _MIN_IMAGE_SIZE:
        return json.dumps({
            "type": "error", "desc": "图片文件太小（可能已损坏或为缩略图）",
            "mood": "neutral", "_error": "file_too_small",
        }, ensure_ascii=False)

    if info["width"] > 0 and info["height"] > 0:
        # 小于 150px → 太大写不动
        if info["width"] < _MIN_IMAGE_DIM or info["height"] < _MIN_IMAGE_DIM:
            return json.dumps({
                "type": "error",
                "desc": f"图片尺寸太小({info['width']}x{info['height']})，无法可靠识别",
                "mood": "neutral", "_error": "image_too_small",
            }, ensure_ascii=False)
        # 小于 700px → 可能是 QQ 缩略图, 警告但仍尝试识别
        if info["width"] < 700 or info["height"] < 700:
            log.warning(
                f"[视觉链路] 图片尺寸偏小({info['width']}x{info['height']})，"
                f"可能是QQ缩略图或压缩版本，识别效果可能下降"
            )

    # ── Step 3: 转 base64 ──
    data_uri, mime = _image_to_base64_data_uri(local_path)
    if not data_uri:
        log.warning("[视觉链路] no_valid_image: base64转换失败")
        return json.dumps({
            "type": "error", "desc": "图片编码失败",
            "mood": "neutral", "_error": "base64_failed",
        }, ensure_ascii=False)

    log.info(
        f"[视觉链路] base64_len={len(data_uri)} mime={mime} "
        f"using VMODEL={VMODEL}"
    )

    # ── Step 4: 构造请求 ──
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": _VISION_PROMPT},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ],
    }]

    if not request_contains_image(messages):
        log.error("[视觉链路] request_without_image: payload不包含image_url")
        return json.dumps({
            "type": "error", "desc": "请求构造失败，未包含图片",
            "mood": "neutral", "_error": "request_without_image",
        }, ensure_ascii=False)

    # ── Step 5: 调用视觉模型 ──
    try:
        r = await asyncio.wait_for(
            sf_client.chat.completions.create(
                model=VMODEL,
                messages=messages,
                max_tokens=600,
                temperature=0.3,
            ),
            timeout=25.0,
        )
        text = (r.choices[0].message.content or "").strip()
        log.info(f"[视觉链路] response_len={len(text)} preview={text[:80]}...")

        # 尝试解析 JSON，失败则包装为纯文本结果
        try:
            m = re.search(r'\{[^{}]*"type"[^{}]*\}', text)
            if m:
                result = json.loads(m.group())
                if isinstance(result, dict) and "desc" in result:
                    result["_vision_raw"] = text[:200]
                    result.setdefault("mood", "neutral")
                    result.setdefault("type", "other")
                    _cache_image(sid, local_path, url, uid, gid, msg_id)
                    return json.dumps(result, ensure_ascii=False)
        except Exception:
            pass

        # 模型返回了非 JSON 自然语言 → 用图片尺寸辅助判断
        _guessed_type = "other"
        if info["width"] > 0 and info["height"] > 0:
            _min_dim = min(info["width"], info["height"])
            if _min_dim < 400:
                _guessed_type = "表情包"  # 小图大概率是表情包
            elif _min_dim < 700:
                _guessed_type = "other"   # 中等尺寸，不确定
            else:
                _guessed_type = "实物照片"  # 大图更可能是照片
        result = {
            "type": _guessed_type,
            "desc": text[:250],
            "mood": "neutral",
            "confidence": "low",
            "_vision_raw": text[:200],
        }
        _cache_image(sid, local_path, url, uid, gid, msg_id)
        return json.dumps(result, ensure_ascii=False)

    except asyncio.TimeoutError:
        log.warning("[视觉链路] model_call_failed: 超时")
        return json.dumps({
            "type": "error", "desc": "视觉模型调用超时",
            "mood": "neutral", "_error": "model_timeout",
        }, ensure_ascii=False)
    except Exception as e:
        log.warning(f"[视觉链路] model_call_failed: {type(e).__name__}: {e}")
        return json.dumps({
            "type": "error", "desc": "视觉模型调用失败",
            "mood": "neutral", "_error": "model_call_failed",
        }, ensure_ascii=False)


# ╔═══════════════════════════════════════════╗
# ║    第五部分 · 结果格式化                      ║
# ╚═══════════════════════════════════════════╝

def should_describe_image_for_chat(img_json: str) -> tuple:
    """根据图片类型决定是否将图片描述传递给聊天模型。

    返回 (should_describe: bool, safe_note: str)。

    规则：
      - meme/sticker: → 不描述，仅标签（表情包内容不由聊天模型处理）
      - meaningful image (screenshot/document/selfie): → 完整描述
      - other / error: → 完整描述
    """
    try:
        data = json.loads(img_json)
    except Exception:
        return True, "[对方发了一张图片]"

    error = data.get("_error", "")
    if error:
        error_hints = {
            "download_failed": "[对方发了一张图片，但图片链接下载失败，无法识别内容]",
            "file_too_small": "[对方发了一张图片，但文件太小/已损坏，无法可靠识别]",
            "image_too_small": f"[对方发了一张图片，但尺寸太小({data.get('desc', '?')})，无法可靠识别]",
            "base64_failed": "[对方发了一张图片，但图片编码失败，无法识别]",
            "request_without_image": "[对方发了一张图片，但请求未成功包含图片，无法识别]",
            "model_timeout": "[对方发了一张图片，视觉模型调用超时，暂未识别出来]",
            "model_call_failed": "[对方发了一张图片，视觉模型调用失败，暂未识别出来]",
            "file_not_found": "[对方发了一张图片，但图片文件丢失，无法识别]",
        }
        return True, error_hints.get(error, f"[对方发了图片，但无法识别: {error}]")

    img_type = data.get("type", "other")
    confidence = data.get("confidence", "medium")

    # meme/sticker 类型 — 不传递内容描述给聊天模型
    meme_types = frozenset({"meme", "表情包", "sticker"})

    if img_type in meme_types:
        return False, "[对方发了一张表情包]"

    # 非 meme 类型但低置信度 → 也当作表情包，不在群聊里瞎回
    if confidence == "low" and img_type not in ("screenshot", "截图", "selfie", "自拍", "document", "文档"):
        return False, "[对方发了一张图片，内容不确定]"

    # 所有其他类型 — 正常描述
    return True, classify_image_response(img_json)


# 图片类型 → 严重度/重要性映射
_IMAGE_TYPE_SEVERITY = {
    # 低严重度 — 基本忽略
    "meme": 0, "表情包": 0, "sticker": 0,
    # 中低严重度 — 可简略提及
    "anime": 1, "二次元图": 1, "插画": 1, "角色设定图": 1,
    "scenery": 1, "风景图": 1, "pet": 1, "宠物图": 1,
    "food": 1, "食物图": 1, "other": 1,
    # 高严重度 — 值得认真回复
    "screenshot": 3, "截图": 3,
    "selfie": 3, "自拍": 3,
    "document": 3, "文档": 3,
    "UI界面": 3, "实物照片": 3,
}


def get_image_response_severity(img_json: str) -> int:
    """返回图片严重度: 0(忽略) / 1(简略) / 2(正常) / 3(重要)。

    考虑视觉模型返回的类型和置信度。
    """
    try:
        data = json.loads(img_json)
    except Exception:
        return 2

    if data.get("_error"):
        return 0

    img_type = data.get("type", "other")
    severity = _IMAGE_TYPE_SEVERITY.get(img_type, 2)

    # 低置信度时降级：不确定是什么图就别回
    confidence = data.get("confidence", "medium")
    if confidence == "low":
        if severity >= 2:
            severity = 1  # 从"值得讨论"降到"简略"
        elif severity == 1:
            severity = 0  # 从"简略"降到"忽略"

    return severity


def classify_image_response(img_json: str) -> str:
    """
    将 see_image() 返回的 JSON 转成给聊天模型的上下文提示。
    不再简短截断，保留更多识别信息。
    """
    try:
        data = json.loads(img_json)
    except Exception:
        return "[对方发了一张图片]"

    img_type = data.get("type", "other")
    desc = data.get("desc", "")
    error = data.get("_error", "")

    # ── 错误类型：生成明确提示 ──
    if error:
        error_hints = {
            "download_failed":
                "[对方发了一张图片，但图片链接下载失败，无法识别内容]",
            "file_too_small":
                "[对方发了一张图片，但文件太小/已损坏，无法可靠识别]",
            "image_too_small":
                f"[对方发了一张图片，但尺寸太小({data.get('desc', '?')})，无法可靠识别]",
            "base64_failed":
                "[对方发了一张图片，但图片编码失败，无法识别]",
            "request_without_image":
                "[对方发了一张图片，但请求未成功包含图片，无法识别]",
            "model_timeout":
                "[对方发了一张图片，视觉模型调用超时，暂未识别出来]",
            "model_call_failed":
                "[对方发了一张图片，视觉模型调用失败，暂未识别出来]",
            "file_not_found":
                "[对方发了一张图片，但图片文件丢失，无法识别]",
        }
        return error_hints.get(error, f"[对方发了图片，但无法识别: {error}]")

    # ── 正常结果 ──
    type_labels = {
        "meme":       "表情包",
        "selfie":     "自拍",
        "screenshot": "截图",
        "pet":        "宠物图",
        "food":       "食物图",
        "scenery":    "风景图",
        "anime":      "二次元图",
        "插画":        "插画",
        "角色设定图":   "角色设定图",
        "UI界面":      "UI界面",
        "文档":        "文档",
        "实物照片":     "实物照片",
        "表情包":       "表情包",
        "other":      "图片",
    }
    label = type_labels.get(img_type, img_type)

    # 格式化描述（保留更多内容）
    if len(desc) > 200:
        desc = desc[:197] + "..."

    return f"[对方发了{label}: {desc}]"
