"""小安QQ机器人插件 - 主入口"""

from nonebot import get_driver
from .logger import log

# ✅ 先加载 handler 等模块（只注册，不会触发循环）
from . import handlers
from . import admin
from . import scheduler_jobs
from . import memory_commands

# ✅ 用启动钩子延迟初始化，避免导入期间触发循环
driver = get_driver()


@driver.on_startup
async def _startup_check():
    from .memory import mem_cleanup, init as mem_init
    from .chat_log import _load_chat_log, _save_chat_log
    from .image import list_image_categories
    from .config import LOCAL_IMG_DIR, SF_API_KEY, CLAUDE_MEMORY_ENABLED

    if SF_API_KEY and SF_API_KEY != "sk-UNSET":
        log.info(f"[启动] SILICONFLOW_API_KEY 已配置")
    else:
        log.error("[启动] 未配置 SILICONFLOW_API_KEY！请在 .env 文件中设置")

    try:
        mem_init()
        log.info("[启动] 记忆系统已初始化")
    except Exception as e:
        log.error(f"[启动] 记忆初始化失败: {e}")

    # ── Claude 记忆同步 ──
    try:
        if CLAUDE_MEMORY_ENABLED:
            from .claude_memory_bridge import sync_on_startup
            result = sync_on_startup()
            if result.get("synced", 0) > 0:
                log.info(f"[启动] Claude 记忆同步: {result['synced']} 条")
    except Exception as e:
        log.warning(f"[启动] Claude 记忆同步失败(不影响主流程): {e}")

    try:
        _load_chat_log()
        log.info("[启动] 对话日志正常")
    except Exception as e:
        log.error(f"[启动] 对话日志异常: {e}")
        _save_chat_log({})

    cats = list_image_categories()
    if cats:
        log.info(f"[启动] 本地图片: {', '.join(cats)}")
    else:
        log.info(f"[启动] 本地图片为空，请在 {LOCAL_IMG_DIR.absolute()} 下放图")

    try:
        from .state_persistence import load_state, load_group_brain_state
        load_state()
        log.info("[启动] 运行时状态已恢复")
        load_group_brain_state()
        log.info("[启动] 群聊大脑状态已恢复")
    except Exception as e:
        log.warning(f"[启动] 状态恢复失败(不影响正常运行): {e}")

    try:
        mem_cleanup()
    except Exception:
        pass

    try:
        from .web_api import setup_web_ui
        setup_web_ui()
    except Exception as e:
        log.warning(f"[启动] Web面板挂载失败: {e}")

    log.info("[启动] 小安已就绪")


@driver.on_shutdown
async def _shutdown_save():
    """关机前保存所有运行时状态。"""
    try:
        from .state_persistence import save_state, save_group_brain_state
        save_state()
        log.info("[关闭] 运行时状态已保存")
        save_group_brain_state()
        log.info("[关闭] 群聊大脑状态已保存")
    except Exception as e:
        log.warning(f"[关闭] 状态保存失败: {e}")
    