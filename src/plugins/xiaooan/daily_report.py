"""
小安每日报道 v2.0
=================
晚间日报：为每个当天聊过天的人发送个性化日报。
master 额外收到一份全局汇总。
"""

from datetime import datetime
from collections import Counter
from typing import Optional

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("daily_report")


async def _build_user_report(uid: int, name: str, entry: dict) -> Optional[str]:
    """为单个用户生成个性化日报，失败返回 None。"""
    try:
        from .config import ds_client, DEEPSEEK_MODEL

        msg_count = entry.get("msg_count", 0)
        messages = entry.get("messages", [])
        topics = entry.get("topics", [])
        summary = entry.get("summary", "")
        first_at = entry.get("first_at", "?")
        last_at = entry.get("last_at", "?")

        today = datetime.now()
        W = "一二三四五六日"
        date_str = f"{today.month}月{today.day}日 星期{W[today.weekday()]}"

        # 收集对话片段
        chat_preview = ""
        for m in messages[-5:]:
            u = m.get("user", "")[:50]
            b = m.get("bot", "")[:50]
            chat_preview += f"{name}: {u}\n小安: {b}\n"

        topic_str = "、".join(topics[:5]) if topics else "闲聊"

        system = (
            f"你是小安，一个18岁的AI女孩。今天是{date_str}。\n"
            f"请给{name}写一段今天的聊天日报。风格像一个贴心的朋友，不是机器报告。\n"
            f"2-4句话，60字以内。可以提到今天聊的话题、对方的情绪、或者一句关心。\n"
            f"不要用【】标题，直接说话。"
        )

        prompt = f"""请给{name}写今天的小结：

- 今天聊了{msg_count}轮
- 话题：{topic_str}
{f'- 摘要：{summary}' if summary else ''}
- 从{first_at}聊到{last_at}

最近的对话：
{chat_preview}"""

        resp = await ds_client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.75,
            max_tokens=200,
        )

        text = (resp.choices[0].message.content or "").strip()
        if not text:
            return None

        return f"🌙 小安日报 | {date_str}\n{text}"

    except Exception as e:
        log.warning(f"[用户日报] {name} 生成失败: {e}")
        return None


async def _build_master_report(master_id: int) -> Optional[str]:
    """为主人生成全局汇总日报。"""
    try:
        from .config import ds_client, DEEPSEEK_MODEL
        from .state import stats
        from .memory import _ml
        from .chat_log import get_today_overview

        today = datetime.now()
        W = "一二三四五六日"
        date_str = f"{today.month}月{today.day}日 星期{W[today.weekday()]}"

        total_msgs = stats.get("total_msgs", 0)
        total_replies = stats.get("total_replies", 0)
        errors = stats.get("errors", 0)

        mem_data = _ml()
        user_count = len(mem_data.get("users", {}))
        total_facts = sum(
            len(u.get("facts", [])) for u in mem_data.get("users", {}).values()
        )

        chat_overview = get_today_overview() or "今天还没有聊天记录"

        system = (
            f"你是小安的日报生成器。今天是{date_str}。\n"
            f"请根据数据生成一份给主人的每日报道。\n"
            f"风格：像一个细心的朋友做的简短日报，不是机器报告。\n"
            f"3-4个板块，总字数200字以内。用【】标出段落标题。"
        )

        prompt = f"""请生成今日报道：

【基础数据】
- 收发：收到{total_msgs}条，回复{total_replies}条，错误{errors}次
- 记忆库：{total_facts}条事实，共{user_count}位朋友

【今日聊天】
{chat_overview[:600]}

请排版输出："""

        resp = await ds_client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.7,
            max_tokens=400,
        )

        report = (resp.choices[0].message.content or "").strip()
        if not report:
            return None

        header = f"📋 小安日报 | {date_str}\n{'─' * 20}\n"
        return header + report

    except Exception as e:
        log.warning(f"[全局日报] 生成失败: {e}")
        return None


async def send_daily_reports(bot) -> dict:
    """给今天所有聊过天的人发日报，master 额外收到全局汇总。
    返回 {"sent": int, "failed": int, "users": list}
    """
    from .chat_log import _load_chat_log, _today_str

    today = _today_str()
    data = _load_chat_log()
    today_data = data.get(today, {})

    if not today_data:
        log.info("[日报] 今天没有聊天记录，跳过")
        return {"sent": 0, "failed": 0, "users": []}

    sent = 0
    failed = 0
    users = []

    for uid_str, entry in today_data.items():
        try:
            uid = int(uid_str)
        except (ValueError, TypeError):
            continue

        name = entry.get("name", uid_str)
        msg_count = entry.get("msg_count", 0)
        if msg_count < 3:
            continue  # 聊太少的不发

        report = await _build_user_report(uid, name, entry)
        if not report:
            failed += 1
            continue

        try:
            await bot.send_private_msg(user_id=uid, message=report)
            sent += 1
            users.append(name)
            log.info(f"[日报] 已发送给 {name}({uid})")
        except Exception as e:
            log.warning(f"[日报] 发送给 {name}({uid}) 失败: {e}")
            failed += 1

    from .config import MASTER_IDS

    # 每位 master 额外发全局汇总
    for mid in MASTER_IDS:
        try:
            master_report = await _build_master_report(mid)
            if master_report:
                await bot.send_private_msg(user_id=mid, message=master_report)
                log.info(f"[日报] 全局汇总已发送给 master {mid}")
        except Exception as e:
            log.warning(f"[日报] 全局汇总发送给 {mid} 失败: {e}")

    log.info(f"[日报] 完成: 发送{sent}人, 失败{failed}人")
    return {"sent": sent, "failed": failed, "users": users}
