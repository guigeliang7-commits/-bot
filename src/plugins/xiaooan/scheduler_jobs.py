"""小安定时任务"""

import random
import time
import asyncio
from datetime import datetime

from nonebot import get_bot
from nonebot.adapters.onebot.v11 import MessageSegment
from nonebot_plugin_apscheduler import scheduler

from .config import ds_client, DEEPSEEK_MODEL, MASTER_IDS
from .logger import log
from .state import active, group_ctx, user_ctx
from .memory import mem_cleanup, get_user_settings
from .relationship import get_relationship, get_latest_topic
from .context import recent_dialogue_text
from .chat_log import generate_chat_summaries, log_conversation
from .clean import clean_reply
from .prompt_builder import get_daily_mood
from .proactive import (
    LEAVE_PATTERNS, PROACTIVE_PLAN,
    _reset_daily_proactive, get_proactive_stage,
    generate_proactive_reply, mark_bot_replied
)
from .sender import send_proactive_bubbles
from .state import cold_signals


@scheduler.scheduled_job("cron", hour=8, minute=0, id="morning")
async def morning_greet():
    """早安 + 定制化每日播报。"""
    try:
        bot = get_bot()
        mood = get_daily_mood()
        from .config import DAILY_BRIEF_ENABLED

        if DAILY_BRIEF_ENABLED:
            from .state import stats as _stats, active
            from .memory import _ml

            mem_data = _ml()
            total_memories = sum(
                len(u.get("facts", [])) + len(u.get("long_term", []))
                for u in mem_data.get("users", {}).values()
            )
            user_count = len(mem_data.get("users", {}))
            active_now = len(active)
            total_msgs = _stats.get("total_msgs", 0)
            total_replies = _stats.get("total_replies", 0)

            W = "一二三四五六日"
            weekday_cn = f"星期{W[datetime.now().weekday()]}"

            prompt = (
                f"你是小安。今天是{datetime.now().strftime('%m月%d日')} {weekday_cn}。\n"
                f"你的状态：{mood['mood']}。\n"
                f"小安已记住了{total_memories}条信息，陪伴过{user_count}位朋友，"
                f"累计收发消息{total_msgs}条，其中有{active_now}位朋友最近聊过。\n\n"
                f"请用2-4句话给你的主人写一段早安播报，要像真人朋友：\n"
                f"- 第一句：早安 + 日期感\n"
                f"- 中间：提一下知道的近况或关心的话\n"
                f"- 最后：一句轻松的结尾\n"
                f"不要像机器人播报，要像朋友发的一条消息。50字以内。"
            )

            r = await ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.85,
                max_tokens=150,
            )
            txt = clean_reply((r.choices[0].message.content or "").strip())
        else:
            r = await ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{
                    "role": "user",
                    "content": f"你是小安，今天状态：{mood['mood']}。写一句简短自然的早安，15字以内。"
                }],
                temperature=0.85
            )
            txt = clean_reply((r.choices[0].message.content or "").strip())

        if txt:
            for mid in MASTER_IDS:
                await bot.send_private_msg(user_id=mid, message=txt)
    except Exception as e:
        log.warning(f"[早安] 失败: {e}")


@scheduler.scheduled_job("cron", hour=3, minute=0, id="mem_cleanup")
async def scheduled_mem_cleanup():
    try:
        mem_cleanup()
    except Exception as e:
        log.warning(f"[记忆清理] 失败: {e}")


@scheduler.scheduled_job("interval", minutes=15, id="chat_summary")
async def scheduled_chat_summary():
    try:
        await generate_chat_summaries()
    except Exception as e:
        log.warning(f"[摘要生成] 失败: {e}")


@scheduler.scheduled_job("interval", minutes=40, id="auto_poke")
async def auto_poke():
    if random.random() > 0.08 or not active:
        return
    try:
        bot = get_bot()
        now = time.time()
        pool = []
        for u, c in active.items():
            if now - c.get("last", 0) >= 3600:
                continue
            if not c.get("gid"):
                continue
            rel = get_relationship(str(u))
            if rel not in ("close", "intimate", "special"):
                continue
            pool.append((u, c))

        if not pool:
            return

        uid, c = random.choice(pool)
        try:
            await bot.call_api("group_poke", group_id=c["gid"], user_id=uid)
        except Exception:
            try:
                await bot.send_group_msg(
                    group_id=c["gid"],
                    message=MessageSegment("poke", {"qq": uid})
                )
            except Exception:
                pass
        log.info(f"[主动戳] -> {c.get('name', uid)}")
    except Exception as e:
        log.warning(f"[主动戳失败] {e}")


@scheduler.scheduled_job("interval", minutes=4, id="smart_reengage")
async def smart_reengage():
    now = time.time()
    hour = datetime.now().hour

    if 0 <= hour < 8 or hour >= 23:
        return

    try:
        bot = get_bot()
    except Exception:
        return

    for uid, st in list(active.items()):
        try:
            settings = get_user_settings(str(uid))
            if not settings.get("proactive_enabled", True):
                continue
            rel = get_relationship(str(uid))
            if rel not in PROACTIVE_PLAN:
                continue

            _reset_daily_proactive(st)

            if st.get("proactive_count", 0) >= 3:
                continue
            if not st.get("awaiting_reply"):
                continue
            if st.get("last_user_at", 0) > st.get("last_bot_at", 0):
                continue

            last_user_text = st.get("last_user_text", "")
            if LEAVE_PATTERNS.search(last_user_text):
                continue

            sid = st.get("sid", "")
            if cold_signals.get(sid, 0) >= 2:
                continue

            gid = st.get("gid")
            if gid and rel not in ("intimate", "special"):
                continue

            gap = now - st.get("last_bot_at", 0)
            if gap < 600 or gap > 4 * 3600:
                continue

            stage = get_proactive_stage(rel, gap, st.get("proactive_stage", 0))
            if not stage:
                continue

            text = await generate_proactive_reply(
                uid=uid,
                name=st.get("name", str(uid)),
                sid=sid,
                rel_level=rel,
                gap_min=int(gap // 60),
                stage=stage,
                last_user_text=st.get("last_user_text", ""),
                latest_topic=get_latest_topic(str(uid)),
                recent_dialogue=recent_dialogue_text(sid, 6),
            )

            if not text or "[NO_SEND]" in text:
                st["proactive_stage"] = max(st.get("proactive_stage", 0), stage)
                continue

            await send_proactive_bubbles(bot, uid, gid, text)

            if sid:
                user_ctx[sid].append({"role": "assistant", "content": text})
            if gid:
                group_ctx[gid].append({
                    "role": "assistant",
                    "content": f"[小安]: {text}"
                })

            st["proactive_stage"] = stage
            st["proactive_count"] = st.get("proactive_count", 0) + 1
            st["last_bot_at"] = time.time()
            st["last_bot_text"] = text[:160]
            st["awaiting_reply"] = True

            log.info(f"[主动续聊] -> {st.get('name', uid)} stage={stage}: {text}")
            log_conversation(uid, st.get("name", str(uid)), "[主动续聊]", text, gid)

        except Exception as e:
            log.warning(f"[主动续聊失败] uid={uid}: {e}")


@scheduler.scheduled_job("interval", seconds=45, id="reminder_check")
async def reminder_check():
    """检查并触发到期的提醒。"""
    try:
        from .reminder import _load, _save
        import time as _time

        now = _time.time()
        with __import__("threading").RLock():
            reminders = _load()
            to_fire = []
            updated = False
            for r in reminders:
                if r.get("fired"):
                    continue
                if r.get("target_ts", 0) <= now:
                    to_fire.append(r)
                    if r.get("repeat") == "daily":
                        r["target_ts"] += 86400
                        updated = True
                    else:
                        r["fired"] = True
                        updated = True
            if updated:
                _save(reminders)

        if to_fire:
            bot = get_bot()
            for r in to_fire:
                try:
                    uid = r.get("uid", 0)
                    content = r.get("content", "提醒")
                    rep = " (每日)" if r.get("repeat") else ""
                    msg = f"⏰ 提醒{rep}：{content[:120]}"
                    await bot.send_private_msg(user_id=uid, message=msg)
                    log.info(f"[提醒] 触发 uid={uid}: {content[:40]}")
                except Exception as e:
                    log.warning(f"[提醒] 发送失败 uid={r.get('uid')}: {e}")
    except Exception as e:
        log.warning(f"[提醒] 检查失败: {e}")


@scheduler.scheduled_job("cron", hour=10, minute=10, id="daily_report")
async def daily_report():
    """每日报道：22:00 给今天聊过天的每个人都发一份个性化日报，master 额外收全局汇总。"""
    try:
        from .daily_report import send_daily_reports
        from .config import DAILY_BRIEF_ENABLED
        if not DAILY_BRIEF_ENABLED:
            return
        bot = get_bot()
        await send_daily_reports(bot)
    except Exception as e:
        log.warning(f"[日报] 定时发送失败: {e}")


@scheduler.scheduled_job("interval", minutes=8, id="goodnight_check")
async def goodnight_check():
    now = time.time()
    hour = datetime.now().hour
    if 2 < hour < 22:
        return

    try:
        bot = get_bot()
    except Exception:
        return

    for uid, c in list(active.items()):
        gap = now - c.get("last", 0)
        if not (900 < gap < 2400):
            continue
        if c.get("goodnight_sent"):
            continue
        if LEAVE_PATTERNS.search(c.get("last_user_text", "")):
            continue

        rel = get_relationship(str(uid))
        if rel in ("stranger", "familiar"):
            continue

        name = c.get("name", "你")
        msg = random.choice([
            "睡了？晚安", "早点睡 晚安",
            f"晚安 {name}", "晚安 明天见",
        ])

        try:
            if c.get("gid"):
                await bot.send_group_msg(
                    group_id=c["gid"],
                    message=MessageSegment.at(uid) + " " + msg
                )
            else:
                await bot.send_private_msg(user_id=uid, message=msg)
            active[uid]["goodnight_sent"] = True
            active[uid]["last_bot_at"] = time.time()
            active[uid]["last_bot_text"] = msg
            active[uid]["awaiting_reply"] = True
            log.info(f"[晚安] -> {name}")
        except Exception as e:
            log.warning(f"[晚安发送失败] {e}")