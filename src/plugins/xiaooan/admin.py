"""小安管理面板"""

import json

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, MessageEvent

from .config import LOCAL_IMG_DIR, is_superuser
from .state import user_ctx, group_modes, active, stats
from .memory import mem_get, mem_del, mem_overview, _ml, _ms
from .relationship import get_relationship
from .chat_log import _load_chat_log, get_today_overview
from .image import list_image_categories
from .prompt_builder import get_daily_mood
from .knowledge_base import list_knowledge, delete_knowledge, get_knowledge_count
from .group_manager import load_config as gm_config, set_welcome, add_rule, remove_rule, get_group_stats

from datetime import datetime
import time


def get_cmd_arg_text(event: MessageEvent, name: str) -> str:
    text = event.get_plaintext().strip()
    prefixes = [f"/{name}", f"／{name}", name]
    for p in prefixes:
        if text.startswith(p):
            return text[len(p):].strip()
    return text


# ── /admin ──

admin_cmd = on_command("admin", priority=1, block=True)

@admin_cmd.handle()
async def admin_handler(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    help_text = (
        "🔧 小安管理面板\n\n"
        "记忆: /admin.mem <QQ>  /admin.memall  /admin.memdel <QQ> <词>\n"
        "  /admin.memclear <QQ>\n"
        "知识库: /admin.kb <QQ>  /admin.kb <QQ> del <词>\n"
        "群管理: /admin.gm welcome <群号> <语>  /admin.gm rule <群号> add/del\n"
        "  /admin.gm stats <群号>\n"
        "上下文: /admin.ctxclear <sid>\n"
        "群模式: /admin.mode <群号> <quiet/active/friend>\n"
        "关系: /admin.rel <QQ>\n"
        "日志: /admin.log  /admin.log <QQ>\n"
        "状态: /admin.stats  /admin.active  /admin.mood\n"
        "日报: /admin.report\n"
        "图片: /admin.imgs"
    )
    await bot.send(event, help_text)


# ── /admin.mem ──

admin_mem = on_command("admin.mem", priority=1, block=True)

@admin_mem.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.mem").split()
    if not parts:
        await bot.send(event, "用法: /admin.mem <QQ号>")
        return
    info = mem_get(parts[0])
    await bot.send(event, info if info else f"没有 {parts[0]} 的记忆")


# ── /admin.memall ──

admin_memall = on_command("admin.memall", priority=1, block=True)

@admin_memall.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    overview = mem_overview()
    d = _ml()
    detail = []
    for uid, info in d["users"].items():
        rel = info.get("relationship", {})
        n = len(info.get("facts", []))
        detail.append(
            f"{info.get('name', uid)} (QQ:{uid})\n"
            f"  关系:{rel.get('level', '?')} 互动:{rel.get('interaction_count', 0)} "
            f"记忆:{n}条 连续:{rel.get('consecutive_days', 0)}天 "
            f"信任:{rel.get('trust_score', 0)} 羁绊:{rel.get('emotional_bond', 0)}"
        )
    text = overview + "\n\n" + "\n".join(detail) if detail else "还没有记忆数据"
    await bot.send(event, text)


# ── /admin.memdel ──

admin_memdel = on_command("admin.memdel", priority=1, block=True)

@admin_memdel.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    arg_text = get_cmd_arg_text(event, "admin.memdel")
    parts = arg_text.split(maxsplit=1)
    if len(parts) < 2:
        await bot.send(event, "用法: /admin.memdel <QQ号> <关键词>")
        return
    mem_del(parts[0], parts[1])
    await bot.send(event, f"已删除 {parts[0]} 含'{parts[1]}'的记忆")


# ── /admin.memclear ──

admin_memclear = on_command("admin.memclear", priority=1, block=True)

@admin_memclear.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.memclear").split()
    if not parts:
        await bot.send(event, "用法: /admin.memclear <QQ号>")
        return
    d = _ml()
    uid = parts[0]
    if uid in d["users"]:
        d["users"][uid]["facts"] = []
        _ms(d)
        await bot.send(event, f"已清空 {uid} 的所有记忆")
    else:
        await bot.send(event, f"未找到 {uid}")


# ── /admin.ctxclear ──

admin_ctxclear = on_command("admin.ctxclear", priority=1, block=True)

@admin_ctxclear.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.ctxclear").split()
    if not parts:
        await bot.send(event, "用法: /admin.ctxclear <sid>")
        return
    user_ctx[parts[0]].clear()
    await bot.send(event, f"已清空 {parts[0]} 的上下文")


# ── /admin.mode ──

admin_mode = on_command("admin.mode", priority=1, block=True)

@admin_mode.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.mode").split()
    if len(parts) < 2 or parts[1] not in ("quiet", "active", "friend"):
        await bot.send(event, "用法: /admin.mode <群号> <quiet/active/friend>")
        return
    try:
        gid = int(parts[0])
    except ValueError:
        await bot.send(event, "群号必须是数字")
        return
    group_modes[gid] = parts[1]
    await bot.send(event, f"群 {gid} 模式已设为 {parts[1]}")


# ── /admin.rel ──

admin_rel = on_command("admin.rel", priority=1, block=True)

@admin_rel.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.rel").split()
    if not parts:
        await bot.send(event, "用法: /admin.rel <QQ号>")
        return
    d = _ml()
    uid = parts[0]
    if uid not in d["users"]:
        await bot.send(event, f"未找到 {uid}")
        return

    u = d["users"][uid]
    rel = u.get("relationship", {})
    prof = u.get("profile", {})
    text = (
        f"📋 {u.get('name', uid)} 的档案\n\n"
        f"关系等级: {rel.get('level', '?')}\n"
        f"互动次数: {rel.get('interaction_count', 0)}\n"
        f"私聊次数: {rel.get('private_chat_count', 0)}\n"
        f"连续天数: {rel.get('consecutive_days', 0)}\n"
        f"信任分: {rel.get('trust_score', 0)}\n"
        f"情感羁绊: {rel.get('emotional_bond', 0)}\n"
        f"戳人次数: {rel.get('poke_count', 0)}\n"
        f"首次见面: {rel.get('first_seen', '?')}\n"
        f"最后活跃: {rel.get('last_seen', '?')}\n\n"
        f"兴趣: {', '.join(prof.get('interests', [])) or '无'}\n"
        f"记忆条数: {len(u.get('facts', []))}"
    )
    await bot.send(event, text)


# ── /admin.stats ──

admin_stats = on_command("admin.stats", priority=1, block=True)

@admin_stats.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    mood = get_daily_mood()
    cats = list_image_categories()
    text = (
        f"📊 运行统计\n\n"
        f"启动时间: {stats['started_at']}\n"
        f"总消息数: {stats['total_msgs']}\n"
        f"总回复数: {stats['total_replies']}\n"
        f"图片发送: {stats['img_sends']}\n"
        f"思考模型: {stats['think_calls']}次\n"
        f"沉默次数: {stats['silences']}\n"
        f"错误次数: {stats['errors']}\n\n"
        f"今日状态: {mood['mood']}\n"
        f"活跃用户: {len(active)}\n"
        f"本地图片: {'、'.join(cats) if cats else '无'}\n"
        f"群模式: {json.dumps(group_modes, ensure_ascii=False) if group_modes else '无'}"
    )
    await bot.send(event, text)


# ── /admin.active ──

admin_active = on_command("admin.active", priority=1, block=True)

@admin_active.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    now = time.time()
    lines = []
    for uid, c in active.items():
        gap = int(now - c.get("last", now))
        lines.append(
            f"{c.get('name', uid)} - {gap}秒前 - "
            f"{'群' + str(c.get('gid', '')) if c.get('gid') else '私聊'} - "
            f"等待回复:{c.get('awaiting_reply', False)} - "
            f"主动阶段:{c.get('proactive_stage', 0)}"
        )
    await bot.send(event, "活跃用户:\n" + "\n".join(lines) if lines else "无活跃用户")


# ── /admin.mood ──

admin_mood = on_command("admin.mood", priority=1, block=True)

@admin_mood.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    mood = get_daily_mood()
    await bot.send(event, f"今日状态: {mood['mood']}\n风格: {mood['style']}")


# ── /admin.log ──

admin_chatlog = on_command("admin.log", priority=1, block=True)

@admin_chatlog.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.log").split()
    if parts:
        try:
            uid = int(parts[0])
        except ValueError:
            await bot.send(event, "用法: /admin.log <QQ号>")
            return

        today = datetime.now().strftime("%Y-%m-%d")
        data = _load_chat_log()
        uid_str = str(uid)
        if today not in data or uid_str not in data[today]:
            await bot.send(event, "今天没有和这个人聊过")
            return
        info = data[today][uid_str]
        name = info.get("name", uid_str)
        msgs = info.get("messages", [])
        lines = [f"今天和{name}的对话（共{len(msgs)}条）："]
        for mm in msgs:
            lines.append(f"[{mm.get('time', '')}] {name}: {mm.get('user', '')}")
            lines.append(f"[{mm.get('time', '')}] 你: {mm.get('bot', '')}")
        detail = "\n".join(lines)
        if len(detail) > 1000:
            for chunk in [detail[i:i+1000] for i in range(0, len(detail), 1000)][:3]:
                await bot.send(event, chunk)
        else:
            await bot.send(event, detail)
    else:
        overview = get_today_overview()
        if len(overview) > 1500:
            overview = overview[:1500] + "\n...(已截断)"
        await bot.send(event, overview)


# ── /status ──

status_cmd = on_command("status", priority=1, block=True)

@status_cmd.handle()
async def status_handler(bot: Bot, event: MessageEvent):
    """运行时状态总览（所有人可用）。"""
    import time as _time
    mood = get_daily_mood()

    # 启动时长
    try:
        started = datetime.fromisoformat(stats["started_at"])
        uptime = datetime.now() - started
        uptime_str = f"{uptime.days}天{uptime.seconds // 3600}小时{(uptime.seconds % 3600) // 60}分钟"
    except Exception:
        uptime_str = "未知"

    # 记忆统计
    d = _ml()
    user_count = len(d.get("users", {}))
    total_facts = sum(len(u.get("facts", [])) for u in d.get("users", {}).values())
    total_lt = sum(len(u.get("long_term", [])) for u in d.get("users", {}).values())

    # API 调用统计（从 model_router 获取，降级处理）
    try:
        from .model_router import _failure_count as _fc, _failure_window as _fw
        recent_failures = sum(1 for t in _fw if _time.time() - t < 3600) if _fw else 0
    except Exception:
        recent_failures = 0

    text = (
        f"📊 小安运行状态\n\n"
        f"启动时间: {stats['started_at'][:19]}\n"
        f"已运行: {uptime_str}\n"
        f"今日状态: {mood['mood']} ({mood['style']})\n\n"
        f"── 消息 ──\n"
        f"总消息: {stats['total_msgs']}条\n"
        f"总回复: {stats['total_replies']}条\n"
        f"图片发送: {stats['img_sends']}次\n"
        f"思考模型: {stats['think_calls']}次\n"
        f"沉默决策: {stats['silences']}次\n"
        f"错误: {stats['errors']}次\n\n"
        f"── 记忆 ──\n"
        f"用户数: {user_count}位\n"
        f"事实: {total_facts}条\n"
        f"长期记忆: {total_lt}条\n\n"
        f"── 当前 ──\n"
        f"活跃用户: {len(active)}位\n"
        f"群模式: {len(group_modes)}个群\n"
    )
    if recent_failures:
        text += f"API近1小时失败: {recent_failures}次\n"

    await bot.send(event, text)


# ── /admin.kb ──

admin_kb = on_command("admin.kb", priority=1, block=True)

@admin_kb.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.kb").split()
    if not parts:
        await bot.send(event, "用法: /admin.kb <QQ号> [del <关键词>]")
        return
    uid = parts[0]
    if len(parts) >= 3 and parts[1] == "del":
        removed = delete_knowledge(uid, parts[2])
        await bot.send(event, f"已删除{removed}条知识")
    else:
        entries = list_knowledge(uid, limit=20)
        count = get_knowledge_count(uid)
        if entries:
            items = "\n".join(f"  {i+1}. [{e.get('category', '')}] {e['content'][:80]}"
                            for i, e in enumerate(entries))
            await bot.send(event, f"{uid} 的知识库（共{count}条）：\n{items}")
        else:
            await bot.send(event, f"{uid} 还没有知识库")


# ── /admin.gm ──

admin_gm = on_command("admin.gm", priority=1, block=True)

@admin_gm.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    parts = get_cmd_arg_text(event, "admin.gm").split(maxsplit=2)
    if not parts:
        await bot.send(event,
            "群管理面板:\n"
            "/admin.gm welcome <群号> <欢迎语>  — 设置入群欢迎（用{name}代替名字）\n"
            "/admin.gm welcome off <群号>  — 关闭欢迎\n"
            "/admin.gm rule <群号> add <关键词>:<回复>  — 添加关键词规则\n"
            "/admin.gm rule <群号> del <关键词>  — 删除规则\n"
            "/admin.gm stats <群号>  — 查看群管理统计"
        )
        return

    sub = parts[0]
    if sub == "welcome":
        if len(parts) < 2:
            await bot.send(event, "用法: /admin.gm welcome <群号> <欢迎语>")
            return
        try:
            gid = int(parts[1])
        except ValueError:
            await bot.send(event, "群号必须是数字")
            return
        if len(parts) >= 3:
            if parts[2] == "off":
                set_welcome(gid, enabled=False)
                await bot.send(event, f"已关闭群{gid}的入群欢迎")
            else:
                set_welcome(gid, enabled=True, message=parts[2])
                await bot.send(event, f"已设置群{gid}的入群欢迎语")
        else:
            cfg = gm_config(gid)
            await bot.send(event,
                f"群{gid}欢迎: {'开' if cfg.get('welcome_enabled') else '关'}\n"
                f"消息: {cfg.get('welcome_message', '')}")

    elif sub == "rule":
        if len(parts) < 3:
            await bot.send(event, "用法: /admin.gm rule <群号> <add/del> <关键词>:<回复>")
            return
        try:
            gid = int(parts[1])
        except ValueError:
            await bot.send(event, "群号必须是数字")
            return
        action_text = parts[2]
        if action_text.startswith("del "):
            kw = action_text[4:].strip()
            removed = remove_rule(gid, kw)
            await bot.send(event, f"已删除{removed}条规则")
        elif action_text.startswith("add "):
            rule_text = action_text[4:].strip()
            if ":" in rule_text:
                kw, reply = rule_text.split(":", 1)
                add_rule(gid, kw.strip(), reply.strip())
                await bot.send(event, f"已添加规则: 「{kw.strip()}」→ {reply.strip()}")
            else:
                add_rule(gid, rule_text)
                await bot.send(event, f"已添加规则: 「{rule_text}」")

    elif sub == "stats":
        if len(parts) < 2:
            await bot.send(event, "用法: /admin.gm stats <群号>")
            return
        try:
            gid = int(parts[1])
        except ValueError:
            await bot.send(event, "群号必须是数字")
            return
        s = get_group_stats(gid)
        await bot.send(event,
            f"群{gid}管理统计:\n"
            f"  关键词规则: {s['rules_count']}条\n"
            f"  进行中投票: {s['active_polls']}个\n"
            f"  禁言中: {s['muted_count']}人\n"
            f"  入群欢迎: {'开' if s['welcome_enabled'] else '关'}"
        )


# ── /admin.report ──

admin_report = on_command("admin.report", priority=1, block=True)

@admin_report.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    from .daily_report import send_daily_report
    await bot.send(event, "正在生成日报...")
    await send_daily_report(bot, event.user_id)


# ── /admin.imgs ──

admin_imgs = on_command("admin.imgs", priority=1, block=True)

@admin_imgs.handle()
async def _(bot: Bot, event: MessageEvent):
    if not is_superuser(event.user_id):
        return
    cats = list_image_categories()
    if cats:
        await bot.send(event, "📁 本地图片分类：\n" + "\n".join(f"  · {c}" for c in cats))
    else:
        await bot.send(
            event,
            f"📁 本地图片文件夹为空\n"
            f"请在 {LOCAL_IMG_DIR.absolute()} 下创建子文件夹并放入图片\n"
            f"例如：{LOCAL_IMG_DIR}/猫咪/1.jpg"
        )