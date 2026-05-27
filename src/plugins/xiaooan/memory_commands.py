"""小安记忆 & 时间线查询命令

普通用户:
  /我的时间线    /今天聊了什么    /今日记忆
  /搜索记忆 关键词   /上次聊 关键词
  /我的档案  /我的设置  /设置 <项目> <开/关>
  /本周总结  /今日复盘  /推荐话题  /我的事件
  /记录事件 标题；说明  /完成事件 关键词
  /传话 QQ号；内容
  /记忆纠错 <旧内容> => <新内容>

管理员:
  /今天和哪些人聊天了   /今日聊天总览   /全局时间线
"""

from datetime import datetime

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, GroupMessageEvent

from .config import TTS_AUTO_ENABLED, is_superuser
from .logger import log
from .timeline_memory import (
    get_user_timeline,
    get_global_timeline,
    get_today_participants,
    search_timeline,
    get_last_event_about,
)
from .memory import (
    answer_memory_question,
    build_weekly_review_text,
    get_chat_stats,
    get_relationship_info,
    get_user_facts,
    get_user_settings,
    list_tracked_events,
    replace_user_memory,
    summarize_habits,
    track_event,
    update_tracked_event_status,
    update_user_settings,
)
from .knowledge_base import get_knowledge_count
from .state import active, group_modes, voice_off

# ━━━━━━━━━━━━━━━━━━━━━━
#  工具函数
# ━━━━━━━━━━━━━━━━━━━━━━

def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _get_arg(event: MessageEvent, cmd: str) -> str:
    """提取命令参数"""
    text = event.get_plaintext().strip()
    for prefix in (f"/{cmd}", f"／{cmd}"):
        if text.startswith(prefix):
            return text[len(prefix):].strip()
    return ""


def _is_group(event: MessageEvent) -> bool:
    return isinstance(event, GroupMessageEvent)


def _private_hint(is_group: bool) -> str:
    """群聊隐私提示"""
    if is_group:
        return "\n\n（涉及个人时间线的内容建议私聊查看，更完整也更安全）"
    return ""


def _parse_switch(value: str):
    val = (value or "").strip().lower()
    if val in {"开", "开启", "on", "true", "1", "yes"}:
        return True
    if val in {"关", "关闭", "off", "false", "0", "no"}:
        return False
    return None


def _format_profile(uid: int) -> str:
    uid_str = str(uid)
    rel = get_relationship_info(uid_str)
    stats = get_chat_stats(uid_str)
    facts = get_user_facts(uid_str, limit=6)
    habits = summarize_habits(uid_str, limit=5)
    settings = get_user_settings(uid_str)
    events = list_tracked_events(uid_str, status="active")[:5]
    active_info = active.get(uid, {})
    voice_enabled = settings.get("tts_enabled")
    if voice_enabled is None:
        voice_enabled = str(uid) not in voice_off if TTS_AUTO_ENABLED else str(uid) in voice_off

    lines = ["【我的档案】"]
    level = rel.get("level", "stranger")
    lines.append(f"关系等级：{level}")
    lines.append(f"累计消息：{stats.get('total_messages', 0)}")
    lines.append(f"首次见面：{stats.get('first_seen', '未知') or '未知'}")
    lines.append(f"最近互动：{stats.get('last_seen', '未知') or '未知'}")
    if habits:
        lines.append("近期习惯/偏好：")
        lines.extend(f"  · {h[:80]}" for h in habits)
    if facts:
        lines.append("近期重要记忆：")
        lines.extend(f"  · {f.get('content', '')[:80]}" for f in facts)
    if events:
        lines.append("正在追踪的事：")
        lines.extend(
            f"  · {e.get('title', '')}" + (f"：{e.get('detail', '')[:40]}" if e.get('detail') else "")
            for e in events
        )
    lines.append("功能开关：")
    lines.append(f"  · 主动续聊：{'开' if settings.get('proactive_enabled', True) else '关'}")
    lines.append(f"  · 每日报告：{'开' if settings.get('daily_report_enabled', True) else '关'}")
    lines.append(f"  · 语音回复：{'开' if voice_enabled else '关'}")
    if active_info.get("last_user_text"):
        lines.append(f"最近一句：{active_info.get('last_user_text', '')[:60]}")
    return "\n".join(lines)


def _format_settings(uid: int) -> str:
    settings = get_user_settings(str(uid))
    voice_enabled = settings.get("tts_enabled")
    if voice_enabled is None:
        voice_enabled = str(uid) not in voice_off if TTS_AUTO_ENABLED else str(uid) in voice_off
    return (
        "【我的设置】\n"
        f"主动续聊：{'开' if settings.get('proactive_enabled', True) else '关'}\n"
        f"每日报告：{'开' if settings.get('daily_report_enabled', True) else '关'}\n"
        f"语音回复：{'开' if voice_enabled else '关'}\n\n"
        "用法：/设置 主动续聊 开\n"
        "支持项目：主动续聊 / 每日报告 / 语音回复"
    )


def _build_today_recap(uid: int, nickname: str = "") -> str:
    date = _today()
    events = get_user_timeline(uid, date=date, limit=50)
    if not events:
        return "今天还没有足够的聊天记录可以复盘。"
    topics = []
    highlights = []
    for e in events[:12]:
        topics.extend(e.get("topics", [])[:3])
        summary = e.get("user_message_summary", "")[:50]
        if summary:
            highlights.append(summary)
    uniq_topics = []
    for topic in topics:
        if topic not in uniq_topics:
            uniq_topics.append(topic)
    title = f"【{nickname or '今日'}复盘】"
    lines = [title, f"记录条数：{len(events)}"]
    if uniq_topics:
        lines.append("主要话题：" + "、".join(uniq_topics[:8]))
    if highlights:
        lines.append("今天主要提到：")
        lines.extend(f"  · {item}" for item in highlights[:6])
    return "\n".join(lines)


def _build_forward_message(event: MessageEvent, sender_name: str, content: str) -> str:
    if _is_group(event):
        return (
            f"小安帮忙传话：\n"
            f"来自群 {event.group_id} 的 {sender_name}：\n"
            f"{content[:300]}"
        )
    return (
        f"小安帮忙传话：\n"
        f"{sender_name} 想对你说：\n"
        f"{content[:300]}"
    )


# ━━━━━━━━━━━━━━━━━━━━━━
#  格式化输出
# ━━━━━━━━━━━━━━━━━━━━━━

def _fmt_user_timeline(events: list, date: str, nickname: str = "") -> str:
    """格式化个人时间线"""
    if not events:
        return f"【今日记忆】\n日期：{date}\n\n今天还没有记录到明显的聊天事件。回聊呀~"

    today_events = [e for e in events if e.get("date") == date]
    if not today_events:
        today_events = events

    lines = [f"【今日记忆】", f"日期：{date}", ""]
    if nickname:
        lines[0] = f"【{nickname} 的时间线】"

    lines.append("今天主要聊了：")
    for i, e in enumerate(today_events[:15], 1):
        t = e.get("time", "?")[:5]
        topics = "、".join(e.get("topics", [])[:4]) or "日常聊天"
        summary = e.get("user_message_summary", "")[:60]
        lines.append(f"{i}. 时间：{t}")
        if topics:
            lines.append(f"   话题：{topics}")
        if summary:
            lines.append(f"   摘要：{summary}")
        lines.append("")

    # 重要事件
    important = [e for e in today_events if e.get("importance", 1) >= 3]
    if important:
        lines.append("重要事件：")
        for e in important[:5]:
            lines.append(f"  · {e.get('user_message_summary', '')[:80]}")
        lines.append("")

    # 话题汇总
    all_topics = set()
    for e in today_events:
        all_topics.update(e.get("topics", [])[:3])
    if all_topics:
        lines.append(f"话题汇总：{'、'.join(list(all_topics)[:10])}")

    return "\n".join(lines)


def _fmt_global_overview(date: str) -> str:
    """格式化全局聊天总览（管理员用）"""
    global_data = get_global_timeline(date)
    participants = global_data.get("participants", [])

    if not participants:
        return f"【今日聊天总览】\n日期：{date}\n\n今天还没有和任何人聊过天。"

    lines = [
        f"【今日聊天总览】",
        f"日期：{date}",
        f"今天一共和 {len(participants)} 位用户聊过。",
        "",
    ]

    for i, p in enumerate(participants, 1):
        uid = p.get("user_id", "?")
        name = p.get("nickname", uid)
        count = p.get("chat_count", 0)
        first = p.get("first_chat_time", "?")[:5]
        last = p.get("last_chat_time", "?")[:5]
        topics = p.get("topics", [])
        important = p.get("important_count", 0)
        emotion = p.get("latest_emotion", "")

        lines.append(f"{i}. {name}（QQ:{uid}）")
        lines.append(f"   时间：{first} - {last}")
        lines.append(f"   聊天次数：{count}")

        if topics:
            lines.append(f"   主要话题：{'、'.join(topics[:6])}")
        if important:
            lines.append(f"   重要事件数：{important}")
        if emotion and emotion != "neutral":
            emo_cn = {"happy": "开心", "sad": "难过", "anxious": "焦虑",
                      "angry": "生气", "grateful": "感谢", "lonely": "孤单",
                      "surprised": "惊讶", "neutral": "平静", "seeking_help": "求助"}
            lines.append(f"   最新情绪：{emo_cn.get(emotion, emotion)}")

        lines.append("")

    # 简单全局摘要
    total_msgs = sum(p.get("chat_count", 0) for p in participants)
    lines.append(f"全天消息轮次总计：{total_msgs}")

    return "\n".join(lines)


def _fmt_search_results(results: list, keyword: str, nickname: str = "") -> str:
    """格式化搜索结果"""
    if not results:
        return f"没有搜到和「{keyword}」相关的时间线记录。"

    lines = [f"搜索「{keyword}」的结果（共 {len(results)} 条）：", ""]
    if nickname:
        lines[0] = f"{nickname} 关于「{keyword}」的记忆："

    for i, e in enumerate(results[:10], 1):
        date = e.get("date", "?")
        t = e.get("time", "?")[:5]
        user_msg = e.get("user_message_summary", "")[:80]
        bot_msg = e.get("bot_reply_summary", "")[:60]
        lines.append(f"{i}. [{date} {t}]")
        if user_msg:
            lines.append(f"   聊到：{user_msg}")
        if bot_msg:
            lines.append(f"   我回：{bot_msg}")
        lines.append("")

    return "\n".join(lines)


# ━━━━━━━━━━━━━━━━━━━━━━
#  普通用户命令
# ━━━━━━━━━━━━━━━━━━━━━━

# /我的时间线
timeline_cmd = on_command("我的时间线", priority=5, block=True)

@timeline_cmd.handle()
async def cmd_my_timeline(bot: Bot, event: MessageEvent):
    try:
        uid = event.user_id
        is_g = _is_group(event)
        date = _today()

        events = get_user_timeline(uid, date=date, limit=50)
        text = _fmt_user_timeline(events, date)
        text += _private_hint(is_g)

        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /我的时间线 失败: {e}")
        await bot.send(event, "查询时间线时出了点问题，稍后再试吧。")


# /今天聊了什么
today_cmd = on_command("今天聊了什么", priority=5, block=True)

@today_cmd.handle()
async def cmd_today_chat(bot: Bot, event: MessageEvent):
    try:
        uid = event.user_id
        is_g = _is_group(event)
        date = _today()

        events = get_user_timeline(uid, date=date, limit=50)
        text = _fmt_user_timeline(events, date)
        text += _private_hint(is_g)

        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /今天聊了什么 失败: {e}")
        await bot.send(event, "查询时出了点问题，稍后再试吧。")


# /今日记忆
today_mem_cmd = on_command("今日记忆", priority=5, block=True)

@today_mem_cmd.handle()
async def cmd_today_memory(bot: Bot, event: MessageEvent):
    try:
        uid = event.user_id
        is_g = _is_group(event)
        date = _today()

        events = get_user_timeline(uid, date=date, limit=50)
        text = _fmt_user_timeline(events, date)
        text += _private_hint(is_g)

        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /今日记忆 失败: {e}")
        await bot.send(event, "查询时出了点问题，稍后再试吧。")


# /搜索记忆 关键词
search_cmd = on_command("搜索记忆", priority=5, block=True)

@search_cmd.handle()
async def cmd_search_memory(bot: Bot, event: MessageEvent):
    try:
        uid = event.user_id
        keyword = _get_arg(event, "搜索记忆")

        if not keyword:
            await bot.send(event, "用法：/搜索记忆 关键词\n例如：/搜索记忆 Claude Code")
            return

        results = search_timeline(user_id=uid, keyword=keyword, limit=15)
        text = _fmt_search_results(results, keyword)

        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /搜索记忆 失败: {e}")
        await bot.send(event, "搜索时出了点问题，稍后再试吧。")


# /上次聊 关键词
last_cmd = on_command("上次聊", priority=5, block=True)

@last_cmd.handle()
async def cmd_last_about(bot: Bot, event: MessageEvent):
    try:
        uid = event.user_id
        keyword = _get_arg(event, "上次聊")

        if not keyword:
            await bot.send(event, "用法：/上次聊 关键词\n例如：/上次聊 作业")
            return

        last_event = get_last_event_about(uid, keyword)
        if not last_event:
            await bot.send(event, f"没有找到上次聊「{keyword}」的记录。")
            return

        date = last_event.get("date", "?")
        t = last_event.get("time", "?")[:5]
        user_msg = last_event.get("user_message_summary", "")[:100]
        bot_msg = last_event.get("bot_reply_summary", "")[:80]
        topics = "、".join(last_event.get("topics", [])[:5])

        lines = [f"上次聊「{keyword}」是在 {date} {t}"]
        if topics:
            lines.append(f"话题：{topics}")
        if user_msg:
            lines.append(f"当时聊到：{user_msg}")
        if bot_msg:
            lines.append(f"我当时回：{bot_msg}")

        await bot.send(event, "\n".join(lines))
    except Exception as e:
        log.warning(f"[命令] /上次聊 失败: {e}")
        await bot.send(event, "查询时出了点问题，稍后再试吧。")


# ━━━━━━━━━━━━━━━━━━━━━━
#  管理员命令
# ━━━━━━━━━━━━━━━━━━━━━━

# /今天和哪些人聊天了
today_users_cmd = on_command("今天和哪些人聊天了", priority=5, block=True)

@today_users_cmd.handle()
async def cmd_today_users(bot: Bot, event: MessageEvent):
    try:
        if not is_superuser(event.user_id):
            await bot.send(event, "只有管理员可以查看全局聊天记录哦。")
            return

        date = _today()
        text = _fmt_global_overview(date)
        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /今天和哪些人聊天了 失败: {e}")
        await bot.send(event, "查询全局记录时出了点问题。")


# /今日聊天总览
overview_cmd = on_command("今日聊天总览", priority=5, block=True)

@overview_cmd.handle()
async def cmd_today_overview(bot: Bot, event: MessageEvent):
    try:
        if not is_superuser(event.user_id):
            await bot.send(event, "只有管理员可以查看全局聊天总览哦。")
            return

        date = _today()
        text = _fmt_global_overview(date)
        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /今日聊天总览 失败: {e}")
        await bot.send(event, "查询全局总览时出了点问题。")


# /我的档案
profile_cmd = on_command("我的档案", priority=5, block=True)

@profile_cmd.handle()
async def cmd_my_profile(bot: Bot, event: MessageEvent):
    try:
        await bot.send(event, _format_profile(event.user_id) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /我的档案 失败: {e}")
        await bot.send(event, "读取档案时出了点问题。")


# /我的设置
settings_cmd = on_command("我的设置", priority=5, block=True)

@settings_cmd.handle()
async def cmd_my_settings(bot: Bot, event: MessageEvent):
    try:
        await bot.send(event, _format_settings(event.user_id))
    except Exception as e:
        log.warning(f"[命令] /我的设置 失败: {e}")
        await bot.send(event, "读取设置时出了点问题。")


# /设置 <项目> <开/关>
set_cmd = on_command("设置", priority=5, block=True)

@set_cmd.handle()
async def cmd_settings(bot: Bot, event: MessageEvent):
    try:
        arg = _get_arg(event, "设置")
        parts = arg.split(maxsplit=1)
        if len(parts) < 2:
            await bot.send(event, _format_settings(event.user_id))
            return
        key, raw_value = parts[0], parts[1]
        value = _parse_switch(raw_value)
        if value is None:
            await bot.send(event, "开关值只支持：开 / 关")
            return

        uid_str = str(event.user_id)
        if key in ("主动续聊", "主动消息"):
            update_user_settings(uid_str, proactive_enabled=value)
            tip = f"主动续聊已{'开启' if value else '关闭'}"
        elif key in ("每日报告", "日报"):
            update_user_settings(uid_str, daily_report_enabled=value)
            tip = f"每日报告已{'开启' if value else '关闭'}"
        elif key in ("语音回复", "语音"):
            update_user_settings(uid_str, tts_enabled=value)
            default_on = TTS_AUTO_ENABLED
            if default_on:
                if value:
                    voice_off.discard(uid_str)
                else:
                    voice_off.add(uid_str)
            else:
                if value:
                    voice_off.add(uid_str)
                else:
                    voice_off.discard(uid_str)
            tip = f"语音回复已{'开启' if value else '关闭'}"
        else:
            await bot.send(event, "暂不支持这个设置项。支持：主动续聊 / 每日报告 / 语音回复")
            return

        await bot.send(event, tip)
    except Exception as e:
        log.warning(f"[命令] /设置 失败: {e}")
        await bot.send(event, "修改设置时出了点问题。")


# /本周总结
weekly_cmd = on_command("本周总结", priority=5, block=True)

@weekly_cmd.handle()
async def cmd_weekly_review(bot: Bot, event: MessageEvent):
    try:
        await bot.send(event, build_weekly_review_text(str(event.user_id)) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /本周总结 失败: {e}")
        await bot.send(event, "生成本周总结时出了点问题。")


# /今日复盘
recap_cmd = on_command("今日复盘", priority=5, block=True)

@recap_cmd.handle()
async def cmd_today_recap(bot: Bot, event: MessageEvent):
    try:
        await bot.send(event, _build_today_recap(event.user_id) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /今日复盘 失败: {e}")
        await bot.send(event, "生成今日复盘时出了点问题。")


# /推荐话题
suggest_topic_cmd = on_command("推荐话题", priority=5, block=True)

@suggest_topic_cmd.handle()
async def cmd_topic_suggestion(bot: Bot, event: MessageEvent):
    try:
        await bot.send(event, _build_topic_suggestions(event.user_id) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /推荐话题 失败: {e}")
        await bot.send(event, "生成推荐话题时出了点问题。")


# /我的事件
my_events_cmd = on_command("我的事件", priority=5, block=True)

@my_events_cmd.handle()
async def cmd_my_events(bot: Bot, event: MessageEvent):
    try:
        events = list_tracked_events(str(event.user_id))[:10]
        if not events:
            await bot.send(event, "我这边还没有在追踪你的长期事件。")
            return
        lines = ["【我的事件】"]
        for item in events:
            detail = item.get("detail", "")
            status = item.get("status", "active")
            lines.append(f"  · {item.get('title', '')} [{status}]" + (f"：{detail[:50]}" if detail else ""))
        await bot.send(event, "\n".join(lines) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /我的事件 失败: {e}")
        await bot.send(event, "查看事件时出了点问题。")


# /记录事件
track_event_cmd = on_command("记录事件", priority=5, block=True)

@track_event_cmd.handle()
async def cmd_track_event(bot: Bot, event: MessageEvent):
    try:
        arg = _get_arg(event, "记录事件")
        if not arg:
            await bot.send(event, "用法：/记录事件 标题；补充说明")
            return
        if "；" in arg:
            title, detail = arg.split("；", 1)
        elif ";" in arg:
            title, detail = arg.split(";", 1)
        else:
            title, detail = arg, ""
        entry = track_event(str(event.user_id), title.strip(), detail.strip())
        if not entry:
            await bot.send(event, "记录事件失败了。")
            return
        await bot.send(event, f"已开始追踪：{entry.get('title', '')}")
    except Exception as e:
        log.warning(f"[命令] /记录事件 失败: {e}")
        await bot.send(event, "记录事件时出了点问题。")


# /传话
forward_cmd = on_command("传话", priority=5, block=True)

@forward_cmd.handle()
async def cmd_forward_message(bot: Bot, event: MessageEvent):
    try:
        arg = _get_arg(event, "传话")
        if "；" in arg:
            target_text, content = arg.split("；", 1)
        elif ";" in arg:
            target_text, content = arg.split(";", 1)
        else:
            await bot.send(event, "用法：/传话 QQ号；想说的话")
            return
        target_text = target_text.strip()
        content = content.strip()
        if not target_text.isdigit() or not content:
            await bot.send(event, "用法：/传话 QQ号；想说的话")
            return
        target_uid = int(target_text)
        if target_uid == event.user_id:
            await bot.send(event, "你这是在让我给你自己传话吗。")
            return
        sender_name = getattr(getattr(event, "sender", None), "card", "") or getattr(getattr(event, "sender", None), "nickname", "") or str(event.user_id)
        msg = _build_forward_message(event, sender_name, content)
        await bot.send_private_msg(user_id=target_uid, message=msg)
        track_event(str(event.user_id), f"传话给{target_uid}", content[:80], category="forward", status="done")
        await bot.send(event, f"好，我已经帮你转给 {target_uid} 了。")
    except Exception as e:
        log.warning(f"[命令] /传话 失败: {e}")
        await bot.send(event, "传话失败了，可能对方暂时收不到私聊。")


# /完成事件
finish_event_cmd = on_command("完成事件", priority=5, block=True)

@finish_event_cmd.handle()
async def cmd_finish_event(bot: Bot, event: MessageEvent):
    try:
        keyword = _get_arg(event, "完成事件")
        if not keyword:
            await bot.send(event, "用法：/完成事件 事件关键词")
            return
        updated = update_tracked_event_status(str(event.user_id), keyword, status="done")
        if not updated:
            await bot.send(event, "我没找到要完成的那条事件。")
            return
        await bot.send(event, f"已标记完成：{updated.get('title', '')}")
    except Exception as e:
        log.warning(f"[命令] /完成事件 失败: {e}")
        await bot.send(event, "更新事件状态时出了点问题。")


# /记忆纠错
memory_fix_cmd = on_command("记忆纠错", priority=5, block=True)

@memory_fix_cmd.handle()
async def cmd_memory_fix(bot: Bot, event: MessageEvent):
    try:
        arg = _get_arg(event, "记忆纠错")
        if "=>" not in arg:
            await bot.send(event, "用法：/记忆纠错 旧内容 => 新内容")
            return
        old_text, new_text = [part.strip() for part in arg.split("=>", 1)]
        if not old_text or not new_text:
            await bot.send(event, "旧内容和新内容都要写。")
            return
        result = replace_user_memory(str(event.user_id), old_text, new_text)
        if result.get("replaced", 0) <= 0:
            await bot.send(event, "我没找到这段旧记忆，没法改。")
            return
        track_event(
            str(event.user_id),
            f"记忆纠错：{old_text[:20]}",
            f"改成：{new_text[:40]}",
            category="memory_fix",
            status="done",
        )
        msg = f"已把 {result.get('replaced', 0)} 条旧记忆替换成新的说法。"
        if result.get("conflicts", 0):
            msg += f" 同时标记了 {result.get('conflicts', 0)} 处冲突痕迹。"
        await bot.send(event, msg)
    except Exception as e:
        log.warning(f"[命令] /记忆纠错 失败: {e}")
        await bot.send(event, "记忆纠错时出了点问题。")


# /记忆问答
memory_qa_cmd = on_command("记忆问答", priority=5, block=True)

@memory_qa_cmd.handle()
async def cmd_memory_qa(bot: Bot, event: MessageEvent):
    try:
        query = _get_arg(event, "记忆问答")
        if not query:
            await bot.send(event, "用法：/记忆问答 你最近记得我提过什么")
            return
        await bot.send(event, answer_memory_question(str(event.user_id), query) + _private_hint(_is_group(event)))
    except Exception as e:
        log.warning(f"[命令] /记忆问答 失败: {e}")
        await bot.send(event, "查询记忆时出了点问题。")


# /我的知识库
my_kb_cmd = on_command("我的知识库", priority=5, block=True)

@my_kb_cmd.handle()
async def cmd_my_kb(bot: Bot, event: MessageEvent):
    try:
        count = get_knowledge_count(str(event.user_id))
        await bot.send(event, f"你当前教过我的知识有 {count} 条。")
    except Exception as e:
        log.warning(f"[命令] /我的知识库 失败: {e}")
        await bot.send(event, "查询知识库时出了点问题。")


# /群设置
my_group_mode_cmd = on_command("群设置", priority=5, block=True)

@my_group_mode_cmd.handle()
async def cmd_group_mode(bot: Bot, event: MessageEvent):
    try:
        if not _is_group(event):
            await bot.send(event, "这个命令要在群里用。")
            return
        gid = event.group_id
        mode = group_modes.get(gid, "normal")
        await bot.send(event, f"当前群聊模式：{mode}")
    except Exception as e:
        log.warning(f"[命令] /群设置 失败: {e}")
        await bot.send(event, "查看群设置时出了点问题。")


# /全局时间线
global_tl_cmd = on_command("全局时间线", priority=5, block=True)

@global_tl_cmd.handle()
async def cmd_global_timeline(bot: Bot, event: MessageEvent):
    try:
        if not is_superuser(event.user_id):
            await bot.send(event, "只有管理员可以查看全局时间线哦。")
            return

        date = _today()
        text = _fmt_global_overview(date)
        await bot.send(event, text)
    except Exception as e:
        log.warning(f"[命令] /全局时间线 失败: {e}")
        await bot.send(event, "查询全局时间线时出了点问题。")
