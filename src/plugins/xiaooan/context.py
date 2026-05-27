"""小安上下文管理 + 冷场保护"""

import re
import time

from .config import ds_client, DEEPSEEK_MODEL
from .logger import log
# ✅ 删掉这行顶层导入：
# from .state import user_ctx, group_ctx, last_interaction, cold_signals, consecutive_questions
from .clean import clean_reply


async def compress_context(ctx_list: list, keep_recent: int = 6) -> list:
    if len(ctx_list) <= keep_recent:
        return ctx_list

    old_part = ctx_list[:-keep_recent]
    recent_part = ctx_list[-keep_recent:]

    text = "\n".join(
        f"{'对方' if m['role'] == 'user' else '你'}: {m.get('content', '')[:120]}"
        for m in old_part
    )

    try:
        r = await ds_client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[{
                "role": "user",
                "content": (
                    "将以下对话压缩为200字以内摘要。必须保留：\n"
                    "1. 用户提到的个人事实（名字、职业、近况）\n"
                    "2. 未解决的问题或承诺\n"
                    "3. 情绪转折点\n"
                    "4. 当前话题的关键上下文\n"
                    "可以省略：寒暄、重复内容、已解决的小问题\n\n" + text
                )
            }],
            max_tokens=300,
            temperature=0.3
        )
        summary = clean_reply((r.choices[0].message.content or "").strip())
        log.info(f"[上下文压缩] {len(old_part)}条->摘要")
        return [{"role": "system", "content": f"[之前对话摘要] {summary}"}] + recent_part
    except Exception as e:
        log.warning(f"[上下文压缩失败] {e}")
        return recent_part


def trim_context(sid: str):
    from .state import user_ctx, last_interaction  # ✅ 延迟导入

    now = time.time()
    last = last_interaction.get(sid, 0)
    gap = now - last
    ctx = user_ctx[sid]

    if gap > 1000 and len(ctx) > 10:
        recent = list(ctx)[-6:]
        ctx.clear()
        for m in recent:
            ctx.append(m)
        log.info(f"[上下文] {sid} 间隔{int(gap)}秒，保留最近6条")

    last_interaction[sid] = now


def build_api_messages(sid: str, system: str,
                       gid: int = None, is_at: bool = False) -> list:
    from .state import user_ctx, group_ctx  # ✅ 延迟导入

    msgs = [{"role": "system", "content": system}]

    if gid:
        # 被@或点名时展示更多上下文（8条），普通参与展示4条
        limit = 24 if is_at else 8
        g_ctx = list(group_ctx[gid])
        # 排除最近一条（就是当前正在处理的消息）
        if g_ctx and len(g_ctx) >= 2:
            g_ctx = g_ctx[:-1]
        g_ctx = g_ctx[-limit:]
        if g_ctx:
            lines = [m.get("content", "")[:120] for m in g_ctx]
            if lines:
                msgs.append({
                    "role": "system",
                    "content": "[群里最近在聊]\n" + "\n".join(lines)
                })

    hist = list(user_ctx[sid])
    if len(hist) > 28:
        hist = hist[-28:]
    msgs.extend(hist)
    return msgs


def recent_dialogue_text(sid: str, limit: int = 6) -> str:
    from .state import user_ctx  # ✅ 延迟导入

    hist = list(user_ctx[sid])[-limit:]
    lines = []
    for m in hist:
        role = "对方" if m["role"] == "user" else "你"
        content = re.sub(r'^\[[^\]]+\]:\s*', '', m.get("content", "")).strip()
        if content:
            lines.append(f"{role}: {content[:80]}")
    return "\n".join(lines[-limit:])


# ── 群聊上下文丰富化 ──

def build_group_context_block(gid: int, bot_name: str = "小安", max_msgs: int = 24) -> str:
    """构建丰富的群聊上下文块，注入到 system prompt 中。

    复用 group_brain 的线程数据，展示多人群聊消息（含发言者名字、@关系），
    让聊天模型理解群聊整体氛围而非只读一个人的消息。
    """
    try:
        from .group_brain import ensure_thread

        thread = ensure_thread(gid)
        recent = list(thread.messages)[-max_msgs:]
        if not recent:
            return ""

        lines = ["[群聊最近动态 — 以下是你看到的多人群聊消息，格式：名字(@了谁): 内容]"]
        shown = 0
        for msg in recent:
            if msg.get("is_bot"):
                continue  # 跳过自己的消息
            at_targets = msg.get("at_targets", [])
            tag = ""
            if at_targets:
                tag = f" (@了{', '.join(at_targets[:3])})"
            name = msg.get("uname", "?")
            text = msg.get("text", "")[:150]
            lines.append(f"  {name}{tag}: {text}")
            shown += 1
            if shown >= max_msgs:
                break

        if shown == 0:
            return ""

        lines.append("")
        lines.append("【注意】你在群聊中。上面是多个人在聊天，不是你一人在和一个人私聊。")
        lines.append('"@了谁"标记了消息的指向对象——这是理解群聊关系的关键。')
        lines.append("回复时要考虑群聊整体氛围，不要像私聊一样追问所有人。")
        lines.append("如果别人在互聊，不要插嘴打断。话题结束后自然加入，不要强行切换。")

        return "\n".join(lines)
    except Exception:
        return ""


# ── 冷场分级 & 追问保护 ──

COLD_PATTERNS = re.compile(
    r'^(嗯|哦|噢|好吧|行吧|ok|好的|嗯嗯|。|\.{1,3}|呵呵|啊|en|em|额)$',
    re.IGNORECASE
)

# 冷场等级
COLD_TIER_NONE = 0        # 正常
COLD_TIER_MILD = 1        # 轻度：1-2 次短回复 → 换话题/发图片
COLD_TIER_MODERATE = 2    # 中度：3-4 次短回复 → 问开放问题
COLD_TIER_SEVERE = 3      # 重度：5+ 次 → 暂时沉默


def is_cold_response(text: str) -> bool:
    return bool(COLD_PATTERNS.match(text.strip()))


def get_cold_tier(cold_count: int) -> int:
    """根据冷场次数返回冷场等级。"""
    from .config import COLD_TIER_1, COLD_TIER_2, COLD_TIER_3
    if cold_count >= COLD_TIER_3:
        return COLD_TIER_SEVERE
    elif cold_count >= COLD_TIER_2:
        return COLD_TIER_MODERATE
    elif cold_count >= COLD_TIER_1:
        return COLD_TIER_MILD
    return COLD_TIER_NONE


def get_cold_tier_hint(cold_tier: int) -> str:
    """根据冷场等级生成策略提示文本。"""
    if cold_tier == COLD_TIER_SEVERE:
        return "对方连续多次回复很短，本轮宁可沉默也不要强行续聊。如果一定要回，只回1-3个字。"
    elif cold_tier == COLD_TIER_MODERATE:
        return "对方最近回复偏冷。不要追问，可以换一个轻松的话题或发个表情/图片活跃气氛。"
    elif cold_tier == COLD_TIER_MILD:
        return "对方回复较短，收短一点，不要长篇。可以尝试换个角度聊。"
    return ""


def get_question_guard_hint(sid: str) -> str:
    from .state import consecutive_questions  # ✅ 延迟导入

    if consecutive_questions.get(sid, 0) >= 2:
        return "（注意：你已经连续追问两轮了，这轮尽量别再用问句结尾。）"
    return ""


def update_question_counter(sid: str, reply: str):
    from .state import consecutive_questions  # ✅ 延迟导入

    if reply.rstrip().endswith(('？', '?')):
        consecutive_questions[sid] = consecutive_questions.get(sid, 0) + 1
    else:
        consecutive_questions[sid] = 0