"""
小安语音消息处理 v2.0
====================
ASR: 下载 QQ 语音消息 → 转文本
TTS: 文本 → SiliconFlow CosyVoice2 → 语音消息
"""

import os
import time
import tempfile
from typing import Optional

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("voice")


# ═══════════════ ASR 语音转文本 ═══════════════

async def download_voice(url: str, timeout: int = 30) -> Optional[str]:
    """下载语音文件到临时目录，返回本地路径。"""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                data = resp.content
                if len(data) < 100:
                    log.warning(f"[语音] 下载的文件太小({len(data)}字节)，可能无效")
                    return None
                ext = ".amr"
                if url.endswith(".silk"):
                    ext = ".silk"
                elif url.endswith(".mp3"):
                    ext = ".mp3"
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
                tmp.write(data)
                tmp.close()
                log.info(f"[语音] 下载完成: {tmp.name} ({len(data)}字节)")
                return tmp.name
            else:
                log.warning(f"[语音] 下载失败 HTTP {resp.status_code}")
                return None
    except Exception as e:
        log.warning(f"[语音] 下载异常: {e}")
        return None


async def transcribe_voice(file_path: str) -> Optional[str]:
    """
    将语音文件转文本。
    使用 SiliconFlow audio/transcriptions 端点 (SenseVoiceSmall)。
    """
    try:
        from .config import SF_API_KEY

        if not SF_API_KEY:
            return None

        # 检查文件大小
        file_size = os.path.getsize(file_path)
        if file_size > 5 * 1024 * 1024:
            log.warning(f"[语音] 文件过大({file_size}字节)，跳过转写")
            return None

        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            # 用 multipart/form-data 调用 audio/transcriptions
            with open(file_path, "rb") as f:
                resp = await client.post(
                    "https://api.siliconflow.cn/v1/audio/transcriptions",
                    headers={
                        "Authorization": f"Bearer {SF_API_KEY}",
                    },
                    files={
                        "file": (os.path.basename(file_path), f, "audio/amr"),
                    },
                    data={
                        "model": "FunAudioLLM/SenseVoiceSmall",
                    },
                )

            if resp.status_code == 200:
                text = resp.json().get("text", "").strip()
                if text:
                    log.info(f"[语音] 转写成功: {text[:100]}")
                    return text
                else:
                    log.info("[语音] 转写结果为空")
                    return None
            else:
                log.info(f"[语音] 转写端点失败 HTTP {resp.status_code}: {resp.text[:200]}")
                return None

    except Exception as e:
        log.info(f"[语音] 转写失败: {e}")
        return None
    finally:
        # 清理临时文件
        try:
            os.unlink(file_path)
        except Exception:
            pass


async def process_voice_message(url: str) -> Optional[str]:
    """
    处理语音消息的完整流水线：下载 → 转写 → 返回文本。
    出错返回 None，不影响聊天主流程。
    """
    try:
        local_path = await download_voice(url)
        if not local_path:
            return None
        text = await transcribe_voice(local_path)
        return text
    except Exception as e:
        log.warning(f"[语音] 处理失败: {e}")
        return None


# ═══════════════ TTS 文本转语音 ═══════════════

async def generate_speech(text: str, voice: str = None) -> Optional[str]:
    """
    文本转语音，返回本地音频文件路径。
    失败返回 None。

    text: 要合成语音的文本（过长会自动截断）
    voice: 音色 URI，默认用 config.TTS_VOICE
    """
    from .config import SF_API_KEY, TTS_MODEL, TTS_VOICE, TTS_RESPONSE_FORMAT
    from .config import TTS_SAMPLE_RATE, TTS_SPEED, TTS_GAIN, TTS_MAX_CHARS

    if not SF_API_KEY:
        log.warning("[TTS] API Key 未配置")
        return None

    if not text or not text.strip():
        return None

    text = text.strip()
    if len(text) > TTS_MAX_CHARS:
        # 在最后一个完整句子处截断
        cut = text[:TTS_MAX_CHARS]
        last_punc = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("\n"))
        if last_punc > TTS_MAX_CHARS // 2:
            text = cut[:last_punc + 1]
        else:
            text = cut
        log.info(f"[TTS] 文本过长，截断至 {len(text)} 字符")

    voice_uri = voice or TTS_VOICE

    try:
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                "https://api.siliconflow.cn/v1/audio/speech",
                headers={
                    "Authorization": f"Bearer {SF_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": TTS_MODEL,
                    "input": text,
                    "voice": voice_uri,
                    "response_format": TTS_RESPONSE_FORMAT,
                    "sample_rate": TTS_SAMPLE_RATE,
                    "speed": TTS_SPEED,
                    "gain": TTS_GAIN,
                    "stream": False,
                },
            )

            if resp.status_code == 200:
                data = resp.content
                if len(data) < 100:
                    log.warning(f"[TTS] 返回音频太小({len(data)}字节)")
                    return None

                ext = TTS_RESPONSE_FORMAT if TTS_RESPONSE_FORMAT != "pcm" else "wav"
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{ext}")
                tmp.write(data)
                tmp.close()
                log.info(f"[TTS] 生成成功: {tmp.name} ({len(data)}字节, {len(text)}字)")
                return tmp.name
            else:
                log.warning(f"[TTS] API 失败 HTTP {resp.status_code}: {resp.text[:200]}")
                return None

    except Exception as e:
        log.warning(f"[TTS] 异常: {e}")
        return None
