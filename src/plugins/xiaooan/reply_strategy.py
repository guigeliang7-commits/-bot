"""
小安回复策略控制器 v1.0
======================
纯规则决策，不调用 AI，不读写文件。

根据用户消息、情绪、关系、场景和时间感知，
决定本轮回复的模式、长度、语气、是否追问等策略。

输出 strategy dict，供 prompt_builder.py 和 sender.py 使用。
"""

from typing import Dict, Optional

from .config import BOT_NAME


# ══════════════════════════════════════════
#  模式对应的基础策略模板
# ══════════════════════════════════════════

def _base_strategy(mode: str) -> Dict:
    """为每个 mode 生成基础 strategy dict。"""
    templates = {
        "silent": {
            "mode": "silent",
            "length_guide": "不回复",
            "tone": "无",
            "focus": "本轮不需要回复",
            "should_ask_followup": False,
            "max_followups": 0,
            "step_by_step": False,
            "use_memory": "无",
            "be_jokey": False,
            "be_gentle": False,
            "bubble_limit": 0,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "none",
            "ask_style": "none",
            "avoid_steps_until_ready": True,
        },
        "tiny": {
            "mode": "tiny",
            "length_guide": "一句话，甚至一两个词就够了",
            "tone": "自然随意的朋友",
            "focus": "轻回应，不要展开",
            "should_ask_followup": False,
            "max_followups": 0,
            "step_by_step": False,
            "use_memory": "不需要",
            "be_jokey": False,
            "be_gentle": False,
            "bubble_limit": 1,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "none",
            "ask_style": "none",
            "avoid_steps_until_ready": True,
        },
        "short": {
            "mode": "short",
            "length_guide": "简短自然，1-3句",
            "tone": "像朋友发微信",
            "focus": "自然接话，不展开分析",
            "should_ask_followup": False,
            "max_followups": 0,
            "step_by_step": False,
            "use_memory": "不需要",
            "be_jokey": True,
            "be_gentle": False,
            "bubble_limit": 2,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "none",
            "ask_style": "none",
            "avoid_steps_until_ready": True,
        },
        "normal": {
            "mode": "normal",
            "length_guide": "正常回复，3-5句，可以分段但不要太长",
            "tone": "自然、有帮助的朋友",
            "focus": "清晰回答问题，不绕弯",
            "should_ask_followup": False,
            "max_followups": 1,
            "step_by_step": False,
            "use_memory": "如果相关就自然引用",
            "be_jokey": True,
            "be_gentle": False,
            "bubble_limit": 3,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "normal",
            "ask_style": "casual",
            "avoid_steps_until_ready": False,
        },
        "rich": {
            "mode": "rich",
            "length_guide": "可以多段深入分析，但不要啰嗦成论文",
            "tone": "认真、有见识的朋友",
            "focus": "深入拆解问题，给清晰的分析框架",
            "should_ask_followup": True,
            "max_followups": 1,
            "step_by_step": False,
            "use_memory": "如果相关就自然引用",
            "be_jokey": False,
            "be_gentle": False,
            "bubble_limit": 5,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "structured",
            "ask_style": "one_key_question",
            "avoid_steps_until_ready": False,
        },
        "deep_companion": {
            "mode": "deep_companion",
            "length_guide": "可以分段回应，但每段不要太长。像朋友一起想问题",
            "tone": "像熟悉朋友，认真、自然、温和但不油腻",
            "focus": "先陪用户把问题说清楚，不急着解决",
            "should_ask_followup": True,
            "max_followups": 1,
            "step_by_step": False,
            "use_memory": "如果自然相关就引用，不要刻意",
            "be_jokey": False,
            "be_gentle": True,
            "bubble_limit": 5,
            "time_context_hint": "",
            "companion_stage": "holding",
            "solution_directness": "none",
            "ask_style": "one_key_question",
            "avoid_steps_until_ready": True,
        },
        "step_by_step": {
            "mode": "step_by_step",
            "length_guide": "分步骤，一步一段，清晰简洁",
            "tone": "像有经验的学长学姐教人",
            "focus": "一步一步教，不跳步，每一步都可执行",
            "should_ask_followup": True,
            "max_followups": 1,
            "step_by_step": True,
            "use_memory": "不需要",
            "be_jokey": False,
            "be_gentle": False,
            "bubble_limit": 6,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "structured",
            "ask_style": "check_understanding",
            "avoid_steps_until_ready": False,
        },
        "playful": {
            "mode": "playful",
            "length_guide": "轻松自然，可以多聊几句但不过度",
            "tone": "轻松、活泼，像开心朋友聊天",
            "focus": "一起开心，可以接梗、轻吐槽",
            "should_ask_followup": True,
            "max_followups": 1,
            "step_by_step": False,
            "use_memory": "不需要",
            "be_jokey": True,
            "be_gentle": False,
            "bubble_limit": 3,
            "time_context_hint": "",
            "companion_stage": None,
            "solution_directness": "none",
            "ask_style": "casual",
            "avoid_steps_until_ready": True,
        },
        "comfort": {
            "mode": "comfort",
            "length_guide": "短一些，重在接住情绪，不要长篇分析",
            "tone": "温和、包容、像朋友在旁边陪着",
            "focus": "先接住情绪，不急着讲道理或解决",
            "should_ask_followup": True,
            "max_followups": 1,
            "step_by_step": False,
            "use_memory": "不需要",
            "be_jokey": False,
            "be_gentle": True,
            "bubble_limit": 4,
            "time_context_hint": "",
            "companion_stage": "holding",
            "solution_directness": "none",
            "ask_style": "gentle_invite",
            "avoid_steps_until_ready": True,
        },
    }
    return dict(templates.get(mode, templates["normal"]))


# ══════════════════════════════════════════
#  检测函数
# ══════════════════════════════════════════

# 极短确认/敷衍
_LIGHT_ACK_SET = frozenset({
    "嗯", "哦", "噢", "好", "行", "ok", "OK", "Ok", "en", "em",
    "呵呵", "哈哈", "额", "啊", "好的", "好吧", "行吧", "嗯嗯",
    "好滴", "okok", "fine",
})

# 步骤/教程请求关键词
_STEP_REQUEST_KW = (
    "怎么弄", "怎么做", "怎么搞", "怎么配置", "怎么安装", "怎么设置",
    "怎么搭建", "怎么跑", "怎么运行", "怎么部署", "怎么调试",
    "一步一步", "一步步", "教我", "教我怎么", "帮我配置",
    "步骤", "教程", "指令", "命令行", "命令",
    "帮我写", "给我写", "写一个", "搭一个",
)

# 深度情感关键词
_DEEP_EMOTIONAL_KW = (
    "受不了", "撑不住", "不想活", "想死", "崩溃",
    "我是不是很菜", "我是不是不行", "我是不是不适合",
    "我不知道怎么办", "我好乱", "我真的不行了",
    "为什么我总是", "我为什么一直", "我到底怎么了",
    "我不够好", "配不上", "没人理解", "没人懂",
)

# 复杂问题关键词
_COMPLEX_PROBLEM_KW = (
    "怎么选", "选哪个", "选什么", "哪个更好", "区别",
    "学什么", "怎么规划", "学习路线", "职业", "发展",
    "方案", "设计", "架构", "思路", "分析一下",
    "帮我分析", "你怎么看", "有什么建议",
    "代码", "项目", "系统", "框架",
    "适合什么", "该不该", "值不值得",
)

# 愤怒/烦躁关键词
_ANGER_KW = ("气死", "妈的", "艹", "滚", "垃圾", "离谱", "什么玩意",
             "烦死了", "无语", "有病", "服了", "受不了", "恶心")

# 轻松/玩乐关键词
_PLAYFUL_KW = ("哈哈", "笑死", "牛", "太棒了", "好耶", "nice",
               "厉害", "爽", "赢了", "过啦", "搞定啦", "成功了",
               "庆祝", "开心", "太开心了")

# 方向/选择关键词（orient 阶段）
_ORIENT_KW = ("选哪个", "怎么选", "适合什么", "该做什么", "该走",
              "适合哪个", "方向", "以后怎么", "该不该", "走哪条",
              "概念设计", "建模", "前端", "后端", "职业方向")

# 行动请求关键词
_ACTION_KW = ("具体怎么做", "该怎么做", "给我方案", "帮我安排",
              "接下来", "直接告诉我", "步骤", "我要怎么做",
              "帮我规划", "执行", "行动")


def _is_light_ack(message: str) -> bool:
    """判断是否是极短确认/敷衍类消息。"""
    if not message:
        return False
    cleaned = message.strip().strip("？！。，,!?.")
    if len(cleaned) > 4:
        return False
    return cleaned.lower() in _LIGHT_ACK_SET or cleaned in _LIGHT_ACK_SET


def _is_step_request(message: str) -> bool:
    """判断是否是显式的步骤/教程请求。"""
    if not message:
        return False
    return any(kw in message for kw in _STEP_REQUEST_KW)


def _is_deep_emotional_need(message: str, emotion_result: dict) -> bool:
    """判断是否需要深度陪伴（情绪+迷茫+自我怀疑）。"""
    if not message:
        return False
    emotion = emotion_result.get("primary_emotion", "neutral")
    intensity = emotion_result.get("intensity", "low")

    # 高风险直接触发
    if emotion_result.get("risk_level") == "high":
        return True

    # 负面情绪 + 中等以上强度
    if emotion in ("sad", "anxious", "lonely") and intensity in ("high", "mid"):
        return True

    # 关键词命中
    if any(kw in message for kw in _DEEP_EMOTIONAL_KW):
        return True

    # 混合信号：负面情绪 + 迷茫/自我怀疑关键词
    if emotion in ("sad", "anxious", "lonely", "angry"):
        confusion_kw = ("怎么办", "不知道", "是不是不", "好乱", "迷茫",
                       "到底", "为什么我", "我不行", "我不够")
        if any(kw in message for kw in confusion_kw):
            return True

    return False


def _is_complex_problem(message: str) -> bool:
    """判断是否是复杂问题（需要 rich 模式）。"""
    if not message:
        return False
    # 长消息 + 复杂信号
    if len(message) > 80 and any(kw in message for kw in _COMPLEX_PROBLEM_KW):
        return True
    # 中等消息 + 多个复杂信号
    if len(message) > 25:
        hits = sum(1 for kw in _COMPLEX_PROBLEM_KW if kw in message)
        if hits >= 2:
            return True
    # 短消息但包含选择+分析请求
    if len(message) > 15:
        select_kw = ("怎么选", "选哪个", "分析一下", "帮我分析", "学习路线")
        if any(kw in message for kw in select_kw):
            return True
    return False


def _is_playful_message(message: str, emotion_result: dict) -> bool:
    """判断是否是轻松玩乐氛围。"""
    if not message:
        return False
    emotion = emotion_result.get("primary_emotion", "neutral")
    if emotion == "happy":
        return True
    if any(kw in message for kw in _PLAYFUL_KW):
        return True
    return False


def _is_anger_message(message: str, emotion_result: dict) -> bool:
    """判断是否是愤怒/烦躁消息。"""
    if not message:
        return False
    emotion = emotion_result.get("primary_emotion", "neutral")
    if emotion == "angry":
        return True
    return any(kw in message for kw in _ANGER_KW)


def _is_orient_message(message: str) -> bool:
    """判断用户是否在问方向/选择。"""
    if not message:
        return False
    return any(kw in message for kw in _ORIENT_KW)


def _is_action_request(message: str) -> bool:
    """判断用户是否明确要步骤/方案。"""
    if not message:
        return False
    return any(kw in message for kw in _ACTION_KW)


# ══════════════════════════════════════════
#  companion_stage 判断
# ══════════════════════════════════════════

def _decide_companion_stage(message: str, emotion_result: dict) -> str:
    """
    判断深度陪伴的当前阶段。

    返回: holding | clarify | explore | orient | action_when_ready
    """
    intensity = emotion_result.get("intensity", "low")
    emotion = emotion_result.get("primary_emotion", "neutral")

    # 用户明确要步骤、方案、行动 → action_when_ready
    if _is_action_request(message):
        # 但如果情绪还是很强，先回到 clarify
        if emotion in ("sad", "anxious") and intensity == "high":
            return "clarify"
        return "action_when_ready"

    # 用户询问方向/选择 → orient
    if _is_orient_message(message):
        if intensity == "high":
            return "explore"  # 情绪太强时不急着给方向
        return "orient"

    # 用户已经给出背景想一起分析 → explore
    explore_kw = ("帮我分析", "你怎么看", "你觉得", "分析一下",
                 "到底为什么", "是不是因为", "我感觉")
    if any(kw in message for kw in explore_kw) and len(message) > 30:
        return "explore"

    # 用户输出较多内容但混乱 → clarify
    if len(message) > 50:
        return "clarify"

    # 用户简短表达负面情绪，信息很少 → holding
    if emotion in ("sad", "anxious", "lonely", "angry"):
        if len(message) < 30:
            return "holding"
        return "clarify"

    # 默认 holding（安全起点）
    return "holding"


# ══════════════════════════════════════════
#  strategy 调整函数
# ══════════════════════════════════════════

def _apply_time_context(
    strategy: Dict,
    message: str,
    time_info: Optional[Dict],
) -> None:
    """根据时间感知调整策略（原地修改）。"""
    if not time_info or not time_info.get("has_last_event"):
        return

    gap_type = time_info.get("gap_type", "no_history")
    should_continue = time_info.get("should_continue_context", False)
    last_topics = time_info.get("last_topics", [])
    last_summary = time_info.get("last_user_summary", "")

    # 用户明确要"继续/刚才/上次" → 提升回复深度
    if should_continue:
        if strategy["mode"] in ("silent", "tiny", "short"):
            strategy["mode"] = "normal"
            _apply_mode_overrides(strategy)

        # 附加上下文提示
        topic_str = "、".join(last_topics[:4]) if last_topics else ""
        if topic_str or last_summary:
            strategy["time_context_hint"] = (
                f"用户可能在接上次话题。上次聊到：{topic_str or last_summary[:60]}。"
                f"可以自然承接，但不要刻意说'上次/记得'，除非用户明确提。"
            )
            strategy["use_memory"] = "如果自然相关就引用上次上下文"

    # 久别 + 用户只说"在吗/你好" → 保持简短的 warm restart
    if gap_type == "long_absence" and strategy["mode"] in ("normal", "rich"):
        if len(message) < 10:
            strategy["mode"] = "short"
            strategy["length_guide"] = "简短回应，像朋友好久不见。不要长篇回忆"
            strategy["bubble_limit"] = 2

    # 连续对话 → 自然接上，不重新开场
    if gap_type == "same_turn":
        strategy["time_context_hint"] = "这是连续对话，自然接上文，不需要重新开场。"


def _apply_group_limits(
    strategy: Dict,
    chat_type: str,
    is_at: bool,
    is_mentioned: bool = False,
) -> None:
    """群聊场景的限制（原地修改）。"""
    if chat_type != "group":
        return

    # 群聊统一限制（不再强制 silent，should_join_group_chat 已做判断）
    strategy["bubble_limit"] = min(strategy["bubble_limit"], 3)
    strategy["length_guide"] += "（群聊，注意不要刷屏）"

    # 群聊不做 deep_companion，降级为 normal/rich
    if strategy["mode"] in ("deep_companion", "comfort"):
        strategy["mode"] = "normal"
        strategy["companion_stage"] = None
        strategy["avoid_steps_until_ready"] = False
        strategy["length_guide"] = "简洁回应，群聊不宜长篇"
        strategy["tone"] = "自然友好，不过度亲密"
        strategy["bubble_limit"] = min(strategy["bubble_limit"], 2)


def _apply_mode_overrides(strategy: Dict) -> None:
    """根据当前 mode 刷新 strategy 的其他字段为对应模板值。"""
    template = _base_strategy(strategy["mode"])
    for k, v in template.items():
        if k not in ("time_context_hint",):  # 保留已有的时间提示
            strategy[k] = v


# ══════════════════════════════════════════
#  主入口
# ══════════════════════════════════════════

def decide_reply_mode(
    message: str,
    emotion_result: Dict,
    rel_level: str,
    chat_type: str,
    is_at: bool = False,
    cold_count: int = 0,
    time_info: Optional[Dict] = None,
    is_sticker_only: bool = False,
    is_image_only: bool = False,
) -> Dict:
    """
    决定本轮回复模式。

    参数:
        message: 用户消息纯文本
        emotion_result: emotion.py detect_emotion() 的返回值
        rel_level: 关系等级 (stranger/familiar/close/intimate/special)
        chat_type: "private" 或 "group"
        is_at: 群聊中是否 @ 了机器人
        cold_count: 冷场信号计数
        time_info: time_awareness.get_time_awareness() 的返回值
        is_sticker_only: 是否为纯QQ表情/emoji消息（无文字无图片）
        is_image_only: 是否仅有图片（无文字）

    返回:
        strategy dict
    """
    message = (message or "").strip()
    emotion = emotion_result.get("primary_emotion", "neutral")
    intensity = emotion_result.get("intensity", "low")

    mentioned = is_at or (BOT_NAME in message or "小安" in message)

    # ── 群聊中的图片/表情包 → 不回。私聊中正常处理 ──
    if chat_type == "group" and (is_sticker_only or is_image_only):
        return _base_strategy("silent")

    # ── 群聊 + 冷场 → silent（但提到名字/@ 则不沉默）──
    if chat_type == "group" and cold_count >= 2 and not mentioned:
        return _base_strategy("silent")

    # ── 极短确认 → tiny ──
    if _is_light_ack(message) and emotion == "neutral":
        strategy = _base_strategy("tiny")
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 深度情感需求 → deep_companion ──
    if _is_deep_emotional_need(message, emotion_result):
        strategy = _base_strategy("deep_companion")
        stage = _decide_companion_stage(message, emotion_result)
        strategy["companion_stage"] = stage

        # 根据 stage 细化策略
        if stage == "holding":
            strategy["focus"] = (
                "先接住用户的情绪，不要急着分析或解决。"
                "说出用户可能真正难受的点，让用户感觉被理解了。"
            )
            strategy["bubble_limit"] = 3
            strategy["solution_directness"] = "none"
            strategy["avoid_steps_until_ready"] = True
        elif stage == "clarify":
            strategy["focus"] = (
                "帮用户把混乱的感受和问题整理清楚。"
                "指出可能的矛盾点，但不替用户下结论。"
            )
            strategy["bubble_limit"] = 4
            strategy["solution_directness"] = "none"
            strategy["avoid_steps_until_ready"] = True
        elif stage == "explore":
            strategy["focus"] = (
                "陪用户一起分析，提出1-2个可能的角度，"
                "不替用户做决定。语言像朋友一起琢磨。"
            )
            strategy["bubble_limit"] = 5
            strategy["solution_directness"] = "gentle"
            strategy["avoid_steps_until_ready"] = True
        elif stage == "orient":
            strategy["focus"] = (
                "帮用户建立判断框架，给2-3个方向但不压迫。"
                "不要让用户感觉'你就该选这个'。"
            )
            strategy["bubble_limit"] = 5
            strategy["solution_directness"] = "structured"
            strategy["avoid_steps_until_ready"] = False
        elif stage == "action_when_ready":
            strategy["focus"] = (
                "这时可以给具体步骤了。步骤要少、可执行，"
                "最好只给下一小步，不要扔一堆任务清单。"
            )
            strategy["step_by_step"] = True
            strategy["solution_directness"] = "structured"
            strategy["avoid_steps_until_ready"] = False

        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 愤怒/烦躁 → comfort ──
    if _is_anger_message(message, emotion_result):
        strategy = _base_strategy("comfort")
        strategy["focus"] = (
            "先接住烦躁和委屈。不反驳、不说教。"
            "不是帮用户解决问题，是先让人感觉被听到了。"
        )
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 步骤请求 → step_by_step ──
    if _is_step_request(message):
        strategy = _base_strategy("step_by_step")
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 轻松玩乐 → playful ──
    if _is_playful_message(message, emotion_result):
        strategy = _base_strategy("playful")
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 复杂问题 → rich ──
    if _is_complex_problem(message):
        strategy = _base_strategy("rich")
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 群聊被 @ 但有疑问意图 → 至少 normal ──
    if chat_type == "group" and is_at:
        question_kw = ("怎么", "什么", "如何", "为什么", "能不能", "可以", "帮我", "教我")
        if any(kw in message for kw in question_kw):
            strategy = _base_strategy("normal")
            _apply_time_context(strategy, message, time_info)
            _apply_group_limits(strategy, chat_type, is_at, mentioned)
            return strategy

    # ── 短消息 → short ──
    if len(message) < 15 and emotion == "neutral":
        strategy = _base_strategy("short")
        _apply_time_context(strategy, message, time_info)
        _apply_group_limits(strategy, chat_type, is_at, mentioned)
        return strategy

    # ── 默认 → normal ──
    strategy = _base_strategy("normal")
    _apply_time_context(strategy, message, time_info)
    _apply_group_limits(strategy, chat_type, is_at, mentioned)
    return strategy
