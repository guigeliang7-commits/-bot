"""
运行时动态配置系统
===============
存储可通过 Web UI 实时修改的配置。
与 config.py 的静态默认值配合：runtime_config 覆盖静态默认值。

存储位置: memory_data/runtime_config.json
"""

import os
import json
import threading
from typing import Optional

from .logger import log

CONFIG_FILE = os.path.join("memory_data", "runtime_config.json")
_lock = threading.Lock()


def _default_config() -> dict:
    return {
        "version": 1,
        # ── API 配置 ──
        "api": {
            # 聊天模型 (对话用)
            "chat": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # 思考模型 (深度推理)
            "think": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # 视觉模型 (图片识别/生成)
            "vision": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # 嵌入模型 (语义检索)
            "embedding": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # 记忆整理 (consolidation)
            "consolidation": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # AI 生图
            "image_gen": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
            # TTS 语音
            "tts": {
                "api_key": "",
                "base_url": "",
                "model": "",
                "enabled": False,
            },
        },
        # ── 人设配置 ──
        "persona": {
            "enabled": False,
            "name": "小安",
            "description": "",
            # 完整人设文本，如果启用则替换系统 prompt 中的人设部分
            "full_prompt": "",
        },
        # ── 模型选择（覆盖 config.py 默认值）──
        "models": {
            "chat_model": "",
            "think_model": "",
            "vision_model": "",
            "embedding_model": "",
            "consolidation_model": "",
            "image_gen_model": "",
            "tts_model": "",
        },
        # ── 行为参数（可覆盖 config.py）──
        "behavior": {
            "bot_name": "",
            "debounce": 0,
            "max_context": 0,
        },
    }


def load_config() -> dict:
    """加载运行时配置。"""
    with _lock:
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return _normalize(data)
        except (json.JSONDecodeError, IOError) as e:
            log.warning(f"[runtime_config] 加载失败: {e}")
        return _default_config()


def save_config(data: dict) -> bool:
    """保存运行时配置。"""
    with _lock:
        try:
            tmp = CONFIG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            if os.path.exists(CONFIG_FILE):
                bak = CONFIG_FILE + ".bak"
                if os.path.exists(bak):
                    os.remove(bak)
                os.rename(CONFIG_FILE, bak)
            os.rename(tmp, CONFIG_FILE)
            return True
        except Exception as e:
            log.error(f"[runtime_config] 保存失败: {e}")
            return False


def _normalize(data: dict) -> dict:
    """回填缺失字段。"""
    default = _default_config()
    for key in default:
        if key not in data:
            data[key] = default[key]
    # 递归检查 api 子配置
    for api_key in default.get("api", {}):
        if api_key not in data.setdefault("api", {}):
            data["api"][api_key] = default["api"][api_key]
    return data


# ── 快捷读取 ──

def get_api_config(api_type: str) -> Optional[dict]:
    """获取指定 API 类型的运行时配置。

    如果运行时配置了 enabled 且有内容，返回 dict。
    否则返回 None（表示使用默认）。
    """
    cfg = load_config()
    api_cfg = cfg.get("api", {}).get(api_type, {})
    if api_cfg.get("enabled") and (api_cfg.get("api_key") or api_cfg.get("model")):
        return api_cfg
    return None


def get_persona() -> Optional[dict]:
    """获取自定义人设。如果未启用返回 None。"""
    cfg = load_config()
    p = cfg.get("persona", {})
    if p.get("enabled") and p.get("full_prompt", "").strip():
        return p
    return None


def get_effective_model(model_type: str, default_model: str) -> str:
    """获取实际使用的模型名（运行时 > 默认）。"""
    cfg = load_config()
    return cfg.get("models", {}).get(model_type, "") or default_model


def get_effective_bot_name() -> str:
    """获取实际使用的 Bot 名。"""
    cfg = load_config()
    return cfg.get("behavior", {}).get("bot_name", "") or "小安"


def build_api_client(api_type: str):
    """根据运行时配置构建 AsyncOpenAI client。

    返回 (client, model) 或 None。
    """
    cfg = get_api_config(api_type)
    if not cfg:
        return None
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(
            api_key=cfg.get("api_key", "sk-UNSET"),
            base_url=cfg.get("base_url", ""),
        )
        return (client, cfg.get("model", ""))
    except Exception as e:
        log.warning(f"[runtime_config] 构建 {api_type} client 失败: {e}")
        return None
