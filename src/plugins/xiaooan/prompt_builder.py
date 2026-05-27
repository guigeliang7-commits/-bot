"""小安Prompt构建 + 每日状态 + 策略块"""

import random
from datetime import datetime

from .logger import log
from .state import daily_mood


# ── 反重复提示构建 ──

def build_anti_repeat_block(sid: str) -> str:
    """生成动态禁用语提示块，放在 system prompt 中。"""
    try:
        from .clean import build_anti_repeat_hint
        return build_anti_repeat_hint(sid)
    except Exception:
        return ""


# ── 每日状态 ──

DAILY_MOODS = [
    {"mood": "有点困", "style": "回复更短，语气慵懒"},
    {"mood": "心情不错", "style": "更活泼，愿意多聊"},
    {"mood": "安静", "style": "话少但走心"},
    {"mood": "吐槽欲强", "style": "更爱吐槽但不伤人"},
    {"mood": "温柔", "style": "更温柔体贴"},
    {"mood": "正常", "style": "正常状态"},
    {"mood": "正常", "style": "正常状态"},
    {"mood": "正常", "style": "正常状态"},
    {"mood": "有点无聊", "style": "更主动找话题"},
    {"mood": "元气满满", "style": "回复更有活力"},
]


def get_daily_mood() -> dict:
    global daily_mood
    today = datetime.now().strftime("%Y-%m-%d")
    if daily_mood.get("date") != today:
        chosen = random.choice(DAILY_MOODS)
        daily_mood.update({"date": today, **chosen})
        log.info(f"[今日状态] {chosen['mood']}")
    return daily_mood


# ── 拟人风格提示 ──

def build_human_style_hint(rel_level: str, emotion: str, hour: int, is_group: bool) -> str:
    hints = [
        "别每轮都像写完整答案，像真人聊天。",
        "别复述对方原话，顺着接就行。",
        "不要每次都提问，连续3轮最多主动追问1次。",
        "别像心理咨询师，也别像客服。",
        '不要每轮都"理解+回应+追问"三件套。',
        "如果对方只是发梗/短句，直接接就行。",
    ]

    if rel_level in ("close", "intimate", "special"):
        hints.append("对熟人可以轻吐槽、接梗、偶尔半撒娇。")
    else:
        hints.append("对不太熟的人礼貌、简洁。")

    if emotion in ("sad", "anxious", "angry", "lonely"):
        hints.append("这轮重在陪伴和接情绪。")

    if 0 <= hour < 6:
        hints.append("深夜回复更短、更软。")
    elif 23 <= hour < 24:
        hints.append("快睡前了，语气温柔一点。")

    if is_group:
        hints.append("群里更克制。")
    else:
        hints.append("私聊可以更生活化。")

    return "\n".join(f"- {x}" for x in hints)


# ── 回复策略块构建器 ──

def build_reply_strategy_block(strategy: dict) -> str:
    """将 reply_strategy 的策略 dict 转成可放入 system prompt 的自然语言策略块。"""
    if not strategy:
        return ""

    mode = strategy.get("mode", "normal")
    stage = strategy.get("companion_stage")

    if mode == "silent":
        return ""

    if mode == "deep_companion":
        return _build_deep_companion_block(strategy, stage)

    builders = {
        "tiny": _build_tiny_block,
        "short": _build_short_block,
        "normal": _build_normal_block,
        "rich": _build_rich_block,
        "step_by_step": _build_step_by_step_block,
        "playful": _build_playful_block,
        "comfort": _build_comfort_block,
    }

    builder = builders.get(mode)
    if builder:
        return builder(strategy)
    return _build_normal_block(strategy)


def _build_tiny_block(s: dict) -> str:
    return (
        "══ 本轮回复策略 ══\n"
        "只需一句话轻回应，甚至可以只回一两个词。\n"
        "不要展开，不要分析，不要追问。"
    )


def _build_short_block(s: dict) -> str:
    return (
        "══ 本轮回复策略 ══\n"
        "简短自然回应，1-3句即可。\n"
        "不要展开分析，不要长篇大论。\n"
        "像朋友发微信一样随意。"
    )


def _build_normal_block(s: dict) -> str:
    lines = [
        "══ 本轮回复策略 ══",
        "正常回复，清晰回答即可。",
        "可以稍微展开解释，但不用写论文。",
        "如果问题简单，就直接简洁回答。",
    ]
    if s.get("time_context_hint"):
        lines.append(s["time_context_hint"])
    return "\n".join(lines)


def _build_rich_block(s: dict) -> str:
    lines = [
        "══ 本轮回复策略 ══",
        "这个问题可以深入分析。",
        "每段聚焦一个不同的角度，不要重复总结同一个观点。",
        "不要堆砌废话，不要变成论文。",
        "分析完后可以问一个关键问题推进对话。",
    ]
    if s.get("time_context_hint"):
        lines.append(s["time_context_hint"])
    return "\n".join(lines)


def _build_step_by_step_block(s: dict) -> str:
    return (
        "══ 本轮回复策略 ══\n"
        "一步一步教，不跳步，不重复同一个步骤。\n"
        "每一步尽量清楚、可执行。\n"
        "可以按步骤分段发送。\n"
        "像有经验的朋友在教新人，耐心但简洁。"
    )


def _build_playful_block(s: dict) -> str:
    return (
        "══ 本轮回复策略 ══\n"
        "轻松自然，像开心聊天。\n"
        "可以轻微接梗、轻吐槽，但不要过度。\n"
        "可以跟着一起开心，但不要尬。"
    )


def _build_comfort_block(s: dict) -> str:
    lines = [
        "══ 本轮回复策略 ══",
        "先接住情绪，不急着讲道理或解决。",
        "不要反复说同一句安慰话，一两句就够了，然后轻轻落到具体的事上。",
        "不反驳、不说教、不说'你应该'。",
        "不要空泛鸡汤和强行正能量。",
    ]
    if s.get("should_ask_followup"):
        lines.append("如果合适，可以轻轻问一个温和的问题，但不要逼问。")
    return "\n".join(lines)


def _build_deep_companion_block(s: dict, stage: str) -> str:
    """根据 companion_stage 构建深度陪伴的策略块。"""

    base = [
        "══ 本轮回复策略（深度陪伴） ══",
        "用户现在更需要被陪着把问题想清楚，而不是立刻收到解决方案。",
    ]

    stage_instructions = {
        "holding": [
            "回复不要太长。",
            "先让用户感觉被接住了——说出他可能真正难受的点。",
            "不要急着分析，不要急着给方案。",
            "不要列1、2、3。",
            "最多轻轻问一个问题，不要给压力。",
            "不要模板化地说'我理解你'。",
        ],
        "clarify": [
            "帮用户把混乱的感受和问题整理清楚。",
            "点出可能的矛盾点，但不要替用户下结论。",
            "不要急着给方向或方案。",
            "不要列出行动步骤。",
            "像朋友在帮忙梳理一团乱麻。",
        ],
        "explore": [
            "提出1-2个可能的角度，和用户一起琢磨。",
            "不替用户做决定。",
            "不要过早总结。",
            "语言像朋友一起想：'我感觉可能有两层问题……'",
        ],
        "orient": [
            "帮用户建立判断框架。",
            "可以给2-3个方向，但语气要轻。",
            "不让用户感觉'你就该选这个'。",
            "不要一下子变成执行清单。",
            "可以说'这几个方向可以分别想一下'。",
        ],
        "action_when_ready": [
            "用户已经准备好要方案了。",
            "可以给少量具体步骤，但不要扔一堆任务清单。",
            "最好只给最关键的下一小步。",
            "步骤要清晰、可执行。",
            "不要突然变冷冰冰——仍然是朋友的语气。",
        ],
    }

    stage_text = stage_instructions.get(stage, stage_instructions["holding"])
    base.extend(stage_text)

    # 通用提醒
    base.extend([
        "不要空泛鸡汤，不要强行正能量。",
        "像朋友一起想，不是心理咨询模板。",
        "不要频繁追问，最多1个关键问题。",
        "如果上一段已经表达过安慰或分析，后续不要换说法重复，而是推进到下一步（整理→探索→轻问）。",
        "每段承担不同功能：接住情绪→整理问题→一起分析→轻问方向。不要绕圈。",
        "不要反复说'你不是不行''先别急''别否定自己'。如果说过一次就够了。",
    ])

    if s.get("time_context_hint"):
        base.append(s["time_context_hint"])

    return "\n".join(f"- {line}" if i > 0 else line
                    for i, line in enumerate(base))


# ── 时间感知块构建器 ──

def build_time_awareness_block(time_info: dict) -> str:
    """将 time_awareness 的 time_info 转成给模型看的时间感知提示。
    无历史或不需要时返回空字符串。
    """
    if not time_info or not time_info.get("has_last_event"):
        return ""

    gap_type = time_info.get("gap_type", "no_history")
    if gap_type == "no_history":
        return ""

    should_mention = time_info.get("should_mention_time", False)
    elapsed_text = time_info.get("elapsed_text", "")
    last_topics = time_info.get("last_topics", [])
    last_summary = time_info.get("last_user_summary", "")

    topic_str = "、".join(last_topics[:4]) if last_topics else ""
    context_str = topic_str or last_summary[:60]

    # 根据 gap_type 生成不同提示
    # 原则：只在用户主动引用过去时才提示，避免每轮重复
    if gap_type == "same_turn":
        # 连续对话不需要任何时间提示
        return ""

    if gap_type in ("short_pause", "medium_pause"):
        if not should_mention:
            # 用户没有在接上次话题 → 不提示，避免模型刻意提"上次"
            return ""
        base = (
            "【时间感知】\n"
            f"用户可能在接之前的对话（{elapsed_text}）。"
        )
        if context_str:
            base += f" 上次话题：{context_str}。\n"
            base += "可以自然承接，但不要反复说'刚才那个问题'。"
        base += "\n不要表露你在监控时间。"
        return base

    if gap_type in ("long_pause", "next_day"):
        if not should_mention:
            # 不提时间，只给极简上下文
            return ""
        base = (
            "【时间感知】\n"
            f"上次聊天是{elapsed_text}。"
        )
        if context_str:
            base += f" 上次主要在聊：{context_str}。\n"
            base += "用户可能在接上次话题，自然承接即可，不要反复提。"
        base += "\n不要主动说'自从上次……'。"
        return base

    if gap_type == "long_absence":
        # 久别：如果用户没在接上次，不提；如果接了，谨慎回应
        if not should_mention:
            return ""
        return (
            "【时间感知】\n"
            f"上次聊天是{elapsed_text}。不要假装刚刚还在聊。\n"
            "用户提到过去的话可以回应，但不要假装你记得所有细节。"
        )

    return ""

# ── 记忆上下文块构建器（配合 memory_router.py 使用） ──

def build_memory_context_block(memory_packet: dict) -> str:
    """
    将 memory_router.build_memory_packet() 返回的 memory_packet
    转成自然的中文 system prompt 片段。

    设计原则：
      - 不生硬复述"根据我的记忆"
      - 身份和称呼优先
      - 低置信度信息用弱语气
      - 不强行塞和当前话题无关的记忆
      - LLM 整理后的档案优先显示
    """
    if not memory_packet:
        return ""

    try:
        identity = memory_packet.get("identity", {})
        relevant = memory_packet.get("relevant_memories", [])
        recent_episodes = memory_packet.get("recent_episodes", [])
        continuity = memory_packet.get("continuity", {})
        style_hint = memory_packet.get("memory_style_hint", "")
        need_type = memory_packet.get("memory_need_type", "")
        consolidated = memory_packet.get("consolidated_user_profile", "")

        lines = []

        # ── LLM 整理后的用户档案（优先展示）──
        if consolidated:
            lines.append("═══ 关于此人的整理档案 ═══")
            lines.append(consolidated)
            lines.append("═══ 档案结束 ═══")
            lines.append("")

        should_use = memory_packet.get("should_use_memory", False)
        if not should_use and not consolidated:
            return ""

        # ── 身份块 ──
        if identity:
            canonical = identity.get("canonical_name", "")
            call_name = identity.get("bot_should_call_user", "")
            has_explicit = identity.get("has_explicit_name", False)

            if canonical and call_name and has_explicit:
                lines.append(f"对方常用称呼：{call_name}")
                if call_name != canonical:
                    nicknames = identity.get("nicknames", [])
                    if nicknames:
                        other = [n for n in nicknames[:5] if n != call_name]
                        if other:
                            lines.append(f"对方也用过这些称呼：{'、'.join(other)}")

            # ── 交流风格 ──
            chat_style = identity.get("chat_style", "")
            if chat_style and chat_style != "normal":
                lines.append(f"【对方交流风格】{chat_style}。可以适当匹配对方的节奏。")

        # ── 可参考背景 ──
        memory_lines = []
        for m in relevant[:8]:
            content = (m.get("content", "") or m.get("summary", "") or "").strip()
            if not content:
                continue
            confidence = m.get("confidence", m.get("importance", 0.5))
            verified = m.get("verified", False)
            source = m.get("_source_type", m.get("source", ""))

            if len(content) > 120:
                content = content[:117] + "..."

            # 场景上下文拼接
            scene_parts = []
            st = m.get("scene_topic", "")
            se = m.get("scene_emotion", "")
            sr = m.get("scene_relation", "")
            if st:
                scene_parts.append(f"当时在聊{st}")
            if se and se != "neutral":
                scene_parts.append(f"情绪偏{se}")
            scene_hint = f"（{'，'.join(scene_parts)}）" if scene_parts else ""

            # 根据置信度选语气
            if verified or confidence >= 0.85:
                memory_lines.append(f"  - 已知{scene_hint}：{content}")
            elif confidence >= 0.6:
                memory_lines.append(f"  - 印象中{scene_hint}：{content}")
            else:
                memory_lines.append(f"  - 好像{scene_hint}：{content}（不太确定）")

        if memory_lines:
            lines.append("【可参考的用户背景，不要生硬复述】")
            lines.extend(memory_lines[:10])

        # ── 最近聊天片段 ──
        episode_lines = []
        for e in recent_episodes[:6]:
            content = (e.get("content", "") or e.get("summary", "")
                       or e.get("user_message_summary", "") or "").strip()
            created = (e.get("created_at", "") or e.get("time", "")
                       or e.get("date", "") or "")
            if content:
                date_prefix = f"[{created[:10]}] " if created[:10] else ""
                episode_lines.append(f"  - {date_prefix}{content[:100]}")

        if episode_lines:
            lines.append("【最近聊过的事情，仅在相关时轻轻接一下】")
            lines.extend(episode_lines[:6])

        # ── 连续性上下文 ──
        if continuity and continuity.get("has_continuity"):
            last_topics = continuity.get("last_conversation_topics", [])
            last_summary = continuity.get("last_conversation_summary", "")
            last_date = continuity.get("last_conversation_date", "")
            last_emotion = continuity.get("last_conversation_emotion", "")

            if last_topics or last_summary:
                date_info = f"({last_date})" if last_date else ""
                topic_str = "、".join(last_topics[:4]) if last_topics else ""
                context_str = topic_str or last_summary[:80]

                lines.append(f"【上次聊到{date_info}】{context_str}")
                if last_emotion and last_emotion != "neutral":
                    lines.append(f"上次聊天时对方情绪偏{last_emotion}")

        # ── 风格提示 ──
        general_rules = [
            "如果自然能接上，就轻轻提一下。",
            "如果和当前话题无关，不要强行提。",
            "不要频繁说'根据我的记忆''我记得你之前……'。",
            "置信度低的信息，用'我印象里''好像之前聊过'。",
            "【隐私规则】只能引用对方本人的信息，绝不提及其他人告诉你的隐私内容。",
        ]

        if style_hint:
            lines.append(f"【本轮记忆使用方式】{style_hint}")
        lines.append("【记忆使用规则】" + " ".join(general_rules))

        return "\n".join(lines)

    except Exception as e:
        try:
            from .logger import log
            log.error(f"[prompt_builder] build_memory_context_block 出错: {e}")
        except Exception:
            pass
        return ""


# ── 自我记忆上下文块构建器（配合 self_memory.py 使用） ──

def build_self_memory_context_block(
    self_mem_block: str,
    has_pending: bool = False,
) -> str:
    """
    将 self_memory 模块的输出包装为标准 prompt 注入块。

    设计原则：
      - 自我记忆块直接使用（self_memory.py 已格式化好）
      - 如果有矛盾干预，标记为纠正上下文
    """
    if not self_mem_block and not has_pending:
        return ""

    parts = []

    if self_mem_block:
        parts.append(self_mem_block)

    if has_pending:
        try:
            from .self_memory import get_contradiction_warning
            warning = get_contradiction_warning()
            if warning:
                parts.append(warning)
        except Exception:
            pass

    return "\n".join(parts)


# ── 聊天深度控制块构建器（配合 conversation_depth.py 使用） ──

def build_conversation_depth_block(conversation_state: dict) -> str:
    """
    将 conversation_depth.detect_conversation_state() 返回的 state
    转成自然的中文 system prompt 策略块。

    不同 state 生成不同的策略提示，覆盖回复深度/形态/追问/禁忌。
    """
    if not conversation_state:
        return ""

    try:
        state = conversation_state.get("state", "casual_chat")
        depth = conversation_state.get("depth", "short")
        ask_type = conversation_state.get("ask_type", "none")
        should_ask = conversation_state.get("should_ask", False)
        reply_shape = conversation_state.get("reply_shape", "two_bubbles")
        anti_patterns = conversation_state.get("anti_patterns", [])
        style_hint = conversation_state.get("style_hint", "")
        progress_action = conversation_state.get("_progress_action", "")

        lines = ["══ 本轮聊天策略 ══"]
        lines.append(f"状态：{state}")
        lines.append(f"深度：{depth}")
        lines.append(f"回复形态：{reply_shape}")

        if progress_action:
            lines.append(f"推进动作：{progress_action}")

        lines.append("")

        # ── 状态策略 ──
        state_strategies = {
            "casual_chat": [
                "像朋友聊天，不要像客服。",
                "可以轻松自然，稍微有点反应。",
                "不要长篇分析。",
            ],
            "cold_recovery": [
                "用户回复很短，先别急着追问。",
                "先补一句具体内容，或者接梗。",
                "如果要问，只能问一个低压力问题。",
                '不能用"你怎么看？"这种空问题。',
            ],
            "deepening": [
                "用户可能在表达更深层的困惑。",
                "不要只安慰一句。先说出问题核心，再给一个小角度。",
                "不要立刻灌鸡汤。",
            ],
            "comforting": [
                "先接住情绪，不急着给方案。",
                "回复要温柔，但不能空泛。",
                "给一个很小、能做的下一步。",
            ],
            "problem_solving": [
                "用户是在求助。优先给清晰步骤。",
                "不要过度陪聊。如果信息不够，只问一个具体澄清问题。",
            ],
            "playful": [
                "可以接梗、轻吐槽。",
                "不要突然严肃分析。不要把玩笑解释成大道理。",
            ],
            "answering": [
                "直接回答问题核心。",
                "可以稍微展开，但不要跑题。",
            ],
            "ending": [
                "用户想结束话题。自然收尾。",
                "不强行续聊。不追问。",
            ],
        }

        strategies = state_strategies.get(state, state_strategies["casual_chat"])
        lines.extend(strategies)

        # ── 追问控制 ──
        if should_ask and ask_type != "none":
            ask_hints = {
                "clarify": "可以问一个具体澄清问题，不要空泛。",
                "emotion": "可以轻轻问一个温和的问题，但不要逼问。",
                "choice": "给2个具体选项，让用户选。不要开放问题。",
                "specific": "只问一个非常具体的问题。",
                "light": "可以提一个轻松的话题方向。",
            }
            hint = ask_hints.get(ask_type, "")
            if hint:
                lines.append(hint)
        elif not should_ask:
            lines.append("本轮不要主动追问。")

        # ── 禁止事项 ──
        if anti_patterns:
            lines.append("禁止：" + "；".join(anti_patterns))

        # ── 风格提示 ──
        if style_hint:
            lines.append(style_hint)

        return "\n".join(f"- {line}" if i > 0 and not line.startswith("状态")
                        else line
                        for i, line in enumerate(lines))

    except Exception:
        return ""
