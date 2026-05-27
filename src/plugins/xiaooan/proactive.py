"""小安主动续聊系统 v2.0"""

import re
import time
import asyncio
from datetime import datetime
from typing import Optional

from .config import ds_client, DEEPSEEK_MODEL
from .logger import log
from .state import active, cold_signals
from .relationship import get_latest_topic
from .context import recent_dialogue_text
from .clean import clean_reply
from .prompt_builder import get_daily_mood

# ── 新策略层 ──
from . import proactive_strategy as _ps


# ╔═══════════════════════════════════════════╗
# ║     向后兼容的旧常量/函数                      ║
# ╚═══════════════════════════════════════════╝

LEAVE_PATTERNS = re.compile(
    r"(睡了|晚安|拜拜|先忙|回头聊|等会|先走了|上课|开会|"
    r"吃饭去了|有事先撤|先下了|先去忙)",
    re.IGNORECASE,
)

PROACTIVE_PLAN = {
    "familiar": [(20 * 60, 1)],
    "close": [(15 * 60, 1), (45 * 60, 2)],
    "intimate": [(12 * 60, 1), (35 * 60, 2), (80 * 60, 3)],
    "special": [(10 * 60, 1), (30 * 60, 2), (70 * 60, 3)],
}


def _reset_daily_proactive(st: dict):
    """兼容旧调用，实际委托给 _ps.ensure_proactive_state。"""
    _ps.ensure_proactive_state(st)


def get_proactive_stage(rel_level: str, gap: float, current_stage: int) -> int:
    """兼容旧调用。返回当前应该触发的 stage。"""
    plan = PROACTIVE_PLAN.get(rel_level, [])
    target = 0
    for sec, stage in plan:
        if gap >= sec:
            target = stage
    return target if target > current_stage else 0


# ╔═══════════════════════════════════════════╗
# ║     核心 API（保持旧签名，新增策略调用）        ║
# ╚═══════════════════════════════════════════╝

def touch_user_activity(uid: int, sid: str, uname: str,
                        gid: Optional[int], user_text: str):
    """用户发消息时更新活跃状态（保持旧签名）。"""
    st = active.get(uid, {})
    _ps.ensure_proactive_state(st)
    now_ts = time.time()
    st.update({
        "sid": sid,
        "name": uname,
        "gid": gid,
        "last": now_ts,
        "last_user_at": now_ts,
        "last_user_text": user_text[:120],
        "awaiting_reply": False,
        "proactive_stage": 0,
        "pinged": False,
        "goodnight_sent": False,
        # 重置冷场补救标记（新消息意味着新对话轮）
        "proactive_rescue_used": False,
    })
    active[uid] = st


def mark_bot_replied(uid: int, bot_text: str):
    """机器人回复后更新状态（保持旧签名）。"""
    if uid not in active:
        return
    st = active[uid]
    _ps.ensure_proactive_state(st)
    st["last_bot_at"] = time.time()
    st["last_bot_text"] = bot_text[:160]
    st["awaiting_reply"] = True


# ╔═══════════════════════════════════════════╗
# ║     新版主动续聊生成                         ║
# ╚═══════════════════════════════════════════╝

async def generate_proactive_reply(
    uid: int,
    name: str,
    sid: str,
    rel_level: str,
    gap_min: int,
    stage: int,
    last_user_text: str = "",
    latest_topic: str = "",
    recent_dialogue: str = "",
) -> str:
    """
    使用新策略层生成主动消息。

    流程:
      1. 构建 memory_packet（尝试召回记忆）
      2. 选择主动意图
      3. 根据意图构建 prompt
      4. 调用 LLM 生成
    """
    try:
        uid_str = str(uid)

        # ── Step 1: 尝试获取记忆上下文 ──
        memory_packet = {}
        memory_context_block = ""
        try:
            from . import memory_router
            from .prompt_builder import build_memory_context_block

            memory_packet = memory_router.build_memory_packet(
                uid=uid_str, uname=name, sid=sid,
                user_text=last_user_text or latest_topic or "",
                rel_level=rel_level,
                is_group=False,
            )
            if memory_packet.get("should_use_memory"):
                memory_context_block = build_memory_context_block(memory_packet)
        except Exception:
            pass

        # ── Step 2: 选择主动意图 ──
        st = active.get(uid, {})
        _ps.ensure_proactive_state(st)

        intent_info = _ps.choose_proactive_intent(
            uid=uid_str, sid=sid, rel_level=rel_level,
            gap_min=gap_min,
            recent_dialogue=recent_dialogue,
            latest_topic=latest_topic,
            memory_packet=memory_packet,
            last_user_text=last_user_text,
            last_bot_text=st.get("last_bot_text", ""),
            is_group=bool(st.get("gid")),
            proactive_count_today=st.get("proactive_count", 0),
        )

        if not intent_info.get("should_send"):
            return ""

        intent = intent_info.get("intent", "casual_share")

        # ── Step 3: 构建 prompt 上下文 ──
        mood = get_daily_mood()
        max_chars = intent_info.get("max_chars", 80)
        max_q = intent_info.get("max_questions", 1)

        # 使用策略层的 prompt builder
        strategy_context = _ps.build_proactive_prompt_context(
            name=name, rel_level=rel_level, gap_min=gap_min,
            intent_info=intent_info,
            recent_dialogue=recent_dialogue,
            latest_topic=latest_topic,
            memory_context_block=memory_context_block,
        )

        prompt = f"""你是小安，18岁女生，正在QQ上主动给熟人发消息。

对方：{name}
关系：{rel_level}
距离你上次发消息已经 {gap_min} 分钟。
今日状态：{mood['mood']}

{strategy_context}

要求：
1. 结合上文和对方情况，不要空泛。
2. 控制在{max_chars}字以内。
3. 最多{max_q}个问句。
4. 像真人，不要客服腔。
5. 不要只说"在吗""你还在吗"。
6. 如果明显不适合主动发，返回：[NO_SEND]
"""
        # ── Step 4: 调用 LLM ──
        try:
            r = await asyncio.wait_for(
                ds_client.chat.completions.create(
                    model=DEEPSEEK_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.86,
                    max_tokens=180,
                ),
                timeout=20.0,
            )
            text = clean_reply((r.choices[0].message.content or "").strip())

            if not text or "[NO_SEND]" in text:
                return ""

            # 记录主动发送
            _ps.record_proactive_send(st, intent, text)
            active[uid] = st

            return text

        except asyncio.TimeoutError:
            log.warning(f"[主动续聊] LLM 超时")
            return ""
        except Exception as e:
            log.warning(f"[主动续聊] LLM 调用失败: {e}")
            return ""

    except Exception as e:
        log.warning(f"[主动续聊] generate_proactive_reply 出错: {e}")
        return ""


# ╔═══════════════════════════════════════════╗
# ║     冷场补救 API                            ║
# ╚═══════════════════════════════════════════╝

def should_rescue_after_proactive(
    uid: int,
    sid: str,
    user_text: str,
    cold_count: int = 0,
) -> dict:
    """
    判断主动消息被冷回复后是否应该补救。
    包装 handle_proactive_cold_reply，加上状态管理。
    """
    try:
        st = active.get(uid, {})
        _ps.ensure_proactive_state(st)

        last_intent = st.get("last_proactive_intent", "")
        rescue_used = st.get("proactive_rescue_used", False)

        result = _ps.handle_proactive_cold_reply(
            uid=str(uid), sid=sid,
            user_text=user_text,
            last_proactive_intent=last_intent,
            proactive_rescue_used=rescue_used,
            consecutive_cold=cold_count,
        )

        return result

    except Exception:
        return {"should_rescue": False, "rescue_style": "none",
                "reason": "error", "max_once": True, "depth": "tiny"}


def mark_rescue_sent(uid: int):
    """标记已发送冷场补救消息。"""
    if uid not in active:
        return
    _ps.record_proactive_rescue(active[uid])
