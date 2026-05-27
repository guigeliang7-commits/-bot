"""
小安聊天深度控制系统 v1.0
========================
纯规则决策——判断每轮回复的深度、形态、追问策略。

与已有模块联动：
  - emotion.py  → 情绪影响 depth/state
  - memory_router.py → memory_packet 影响 state
  - context.py  → consecutive_questions / cold_signals

所有函数 try/except 兜底，返回合理默认值。
"""

import re
from typing import List, Dict, Optional


# ╔═══════════════════════════════════════════╗
# ║       第一部分 · 冷场短回复分类               ║
# ╚═══════════════════════════════════════════╝

_ACKNOWLEDGEMENT = re.compile(
    r'^(?:嗯+|哦+|噢+|额|啊|好|行|ok|OK|Ok|好的|好吧|行吧|'
    r'嗯嗯|好滴|okok|fine|知道了|明白了|懂了|收到|了解|'
    r'可以|行吧行吧|好嘞)+$',
    re.IGNORECASE,
)

_AWKWARD_LAUGH = re.compile(
    r'^(?:哈{2,}|呵{1,}|笑死|绷不住|蚌埠|草|6|666|'
    r'笑不活|笑了|太草了|乐|真笑了)+$',
    re.IGNORECASE,
)

_LOW_ENERGY = re.compile(
    r'(?:累死|好累|好困|没力气|没精神|'
    r'不想动|懒得动|不想说|懒得说|没心情|'
    r'躺平|摆烂|不想想|不想聊|不想讲话)'
)

_UNSURE = re.compile(
    r'^(?:不知道|不会|不懂|没想法|不太懂|不清楚|不确定|'
    r'想不到|想不出|没概念|不了解|不会弄|不懂这个)+$'
)

_PASSIVE_AGREE = re.compile(
    r'^(?:都行|随便|还行|可以吧|差不多|就这样|也还好|'
    r'一般|普通|正常|还可以|也行|就那样|无所谓)+$'
)

_TOPIC_END = re.compile(
    r'(?:算了|不聊了|先这样|就到这|不说了|下次再说|'
    r'改天聊|先忙|先这样吧|到这吧|不想说了)'
)

_COLD_RECOVERY_SIGNALS = re.compile(
    r'(?:你说得(?:太|好|有点)(?:客服|机器人|AI|官方|死板|'
    r'机械|生硬|冷|假|敷衍)|'
    r'你(?:好像|像|怎么)(?:机器人|AI|客服)|'
    r'能不能(?:自然点|正常点|像人一点|别这样))'
)


def classify_cold_reply(user_text: str, recent_dialogue: str = "") -> dict:
    """
    识别用户短回复的类型，决定如何处理冷场/尴尬。

    返回:
      { "type": str, "confidence": float, "handle": str }
    """
    try:
        text = (user_text or "").strip()
        if not text:
            return {"type": "not_cold", "confidence": 0.0, "handle": ""}

        # 1. 客服腔投诉（最高优先级，因为可能和其他模式重叠）
        if _COLD_RECOVERY_SIGNALS.search(text):
            return {"type": "complaint_style", "confidence": 0.8,
                    "handle": "立刻调整语气，更随意自然"}

        # 2. 被动同意（在低能量之前，避免"都行"被误判）
        if _PASSIVE_AGREE.match(text):
            return {"type": "passive_agree", "confidence": 0.8,
                    "handle": "帮用户推进下一步，不停在'那好吧'"}

        # 3. 低能量（在话题结束之前，避免"不想说了"被误判为结束）
        if _LOW_ENERGY.search(text):
            return {"type": "low_energy", "confidence": 0.8,
                    "handle": "降低强度，更短更温柔，不给任务"}

        # 4. 话题结束
        if _TOPIC_END.search(text):
            return {"type": "topic_end", "confidence": 0.85,
                    "handle": "自然收尾，不强行续聊"}

        # 5. 不确定
        if _UNSURE.match(text):
            return {"type": "unsure", "confidence": 0.85,
                    "handle": "给两个具体选择，不反问'你怎么想'"}

        # 6. 尴尬笑
        if _AWKWARD_LAUGH.match(text):
            return {"type": "awkward_laugh", "confidence": 0.85,
                    "handle": "接梗或轻吐槽，不突然长篇分析"}

        # 7. 确认
        if _ACKNOWLEDGEMENT.match(text):
            return {"type": "acknowledgement", "confidence": 0.85,
                    "handle": "补一句有信息量的话，然后自然收尾"}

        # 8. 短消息（通用冷信号）
        if len(text) <= 4:
            return {"type": "short_generic", "confidence": 0.4,
                    "handle": "简短回应，可能有冷场风险"}

        return {"type": "not_cold", "confidence": 0.0, "handle": ""}

    except Exception:
        return {"type": "not_cold", "confidence": 0.0, "handle": ""}


# ╔═══════════════════════════════════════════╗
# ║      第二部分 · 连续追问控制                  ║
# ╚═══════════════════════════════════════════╝

_QUESTION_END = re.compile(r'[？?]$')

_LOW_ENERGY_SIGNALS = re.compile(
    r'(?:累|困|不想|懒得|随便|无所谓|没力气|没精神|躺平)'
)

_EMPTY_QUESTIONS = re.compile(
    r'(?:你觉得呢|你怎么看|你怎么想|你觉着呢|你觉得|'
    r'你有什么想法|说说你的想法|你是什么感觉)$'
)


def should_suppress_question(
    recent_dialogue: str = "",
    consecutive_questions: int = 0,
) -> bool:
    """
    判断本轮是否应该抑制追问。

    规则:
      1. 连续两轮都在问 → 第三轮不再问
      2. 用户表现出低能量 → 不追问
      3. 上一轮问的是空问题 → 本轮不追问
    """
    try:
        if consecutive_questions >= 2:
            return True

        dialogue = (recent_dialogue or "").strip()
        if not dialogue:
            return False

        # 检查用户最近是否低能量
        if _LOW_ENERGY_SIGNALS.search(dialogue):
            return True

        # 检查上轮是不是空问题
        # 简单检测：最近一段机器人回复是否以空问题结尾
        lines = dialogue.split("\n")
        for line in reversed(lines):
            line = line.strip()
            if line.startswith("你:") or line.startswith("小安:"):
                if _EMPTY_QUESTIONS.search(line):
                    return True
                break

        return False

    except Exception:
        return consecutive_questions >= 2


# ╔═══════════════════════════════════════════╗
# ║     第三部分 · 推进动作选择                   ║
# ╚═══════════════════════════════════════════╝

def choose_progress_action(
    state: str,
    user_text: str = "",
    emotion_result: Optional[dict] = None,
) -> str:
    """
    选择本轮回复必须包含的"推进动作"。

    返回:
      answer_directly / add_new_angle / catch_emotion /
      give_options / play_along / natural_close / next_step
    """
    try:
        emotion = (emotion_result or {}).get("primary_emotion", "neutral")

        # 按 state 选择默认动作
        state_actions = {
            "answering":        "answer_directly",
            "problem_solving":  "next_step",
            "comforting":       "catch_emotion",
            "deepening":        "add_new_angle",
            "playful":          "play_along",
            "ending":           "natural_close",
            "cold_recovery":    "give_options",
            "casual_chat":      "play_along",
        }

        action = state_actions.get(state, "answer_directly")

        # 情绪覆盖
        if emotion in ("sad", "anxious", "lonely"):
            if action in ("answer_directly", "play_along"):
                action = "catch_emotion"

        # cold_recovery 子类型微调
        text = (user_text or "").strip()
        cold = classify_cold_reply(text)
        if cold["type"] == "unsure":
            action = "give_options"
        elif cold["type"] == "acknowledgement":
            action = "next_step"
        elif cold["type"] == "topic_end":
            action = "natural_close"
        elif cold["type"] == "low_energy":
            action = "catch_emotion"

        return action

    except Exception:
        return "answer_directly"


# ╔═══════════════════════════════════════════╗
# ║    第四部分 · 主状态检测                       ║
# ╚═══════════════════════════════════════════╝

# ── 深度困惑/迷茫信号 ──
_DEEP_CONFUSION = re.compile(
    r'(?:迷茫|不知道.*怎么办|不知道.*怎么选|'
    r'不知道.*方向|不知道.*适合|'
    r'我是不是.*不行|我是不是.*不适合|'
    r'为什么.*总是|我是不是很菜|'
    r'好乱|不知道.*做什么|看不到.*方向|'
    r'觉得自己.*没用|否定自己|'
    r'好像什么都.*不行|找不到.*意义)'
)

# ── 问题求助信号 ──
_PROBLEM_SOLVING_SIGNAL = re.compile(
    r'(?:怎么弄|怎么做|怎么搞|怎么配置|怎么安装|怎么设置|'
    r'怎么搭建|怎么跑|怎么部署|怎么调试|怎么连|怎么接|'
    r'怎么解决|怎么办|怎么处理|怎么修复|怎么改|'
    r'帮我.*写|帮我.*看|帮我.*改|帮我.*弄|'
    r'步骤|教程|指令|命令行|命令|代码|'
    r'报错|出错|不对|不行|没用|不生效|失败了|'
    r'疼|痛|肿|不舒服|什么症状|该吃什么|'
    r'怎么.*选|选哪个|什么.*更好|推荐|建议|'
    r'区别|用什么|哪个.*好|怎么.*规划)'
)

# ── 情绪信号 ──
_EMOTION_NEED = re.compile(
    r'(?:难过|伤心|崩溃|撑不住|受不了|'
    r'想哭|哭了|好累|心累|'
    r'焦虑|压力|烦躁|烦死了|'
    r'不开心|郁闷|丧|低落|'
    r'生气|愤怒|气死|委屈)'
)

# ── 轻松信号 ──
_PLAYFUL_SIGNAL = re.compile(
    r'(?:哈哈|笑死|牛|太棒了|好耶|nice|厉害|'
    r'爽|赢了|赢麻|过啦|搞定啦|成功了|'
    r'庆祝|开心.*死|太开心|'
    r'哈哈.*笑|绷不住|笑不活)'
)

# ── 结束信号 ──
_ENDING_SIGNAL = re.compile(
    r'(?:算了|不聊了|先这样|就到这|不说了|'
    r'下次再说|改天聊|先忙|先撤|先溜|'
    r'不打扰了|休息了|睡觉了|晚安|拜拜|bye)',
    re.IGNORECASE,
)

# ── 延续信号 ──
_CONTINUING_SIGNAL = re.compile(
    r'(?:继续|接着|刚才那个|上次那个|然后呢|'
    r'后来呢|接下来|接着说|再讲讲|'
    r'那个.*怎么样|那个.*怎么弄)'
)


def detect_conversation_state(
    user_text: str = "",
    recent_dialogue: str = "",
    emotion_result: Optional[dict] = None,
    rel_level: str = "",
    memory_packet: Optional[dict] = None,
    consecutive_questions: int = 0,
    cold_signal_count: int = 0,
    is_group: bool = False,
    is_at: bool = False,
) -> dict:
    """
    判断当前对话状态——决定深/浅/快/慢。

    返回完整 conversation_state dict。
    """
    try:
        text = (user_text or "").strip()
        emotion = (emotion_result or {}).get("primary_emotion", "neutral")
        intensity = (emotion_result or {}).get("intensity", "low")
        mp = memory_packet or {}

        # ── 群聊特殊处理 ──
        if is_group and not is_at:
            return _build_state(
                "casual_chat", "short", "none", "one_liner",
                should_ask=False,
                style_hint="群聊回复更短，不刷屏。被@才多说一句。",
                reason="群聊默认简短",
            )

        # ── 1. 结束信号（最高优先级） ──
        if _ENDING_SIGNAL.search(text):
            return _build_state(
                "ending", "tiny", "none", "one_liner",
                should_ask=False,
                style_hint="用户想结束话题。自然收尾，不强行续聊。不追问。",
                anti_patterns=["追问", "长篇分析", "强制续命"],
                reason="用户发送了结束信号",
            )

        # ── 2. 轻松 → playful（在冷场检测之前） ──
        if _PLAYFUL_SIGNAL.search(text) or emotion == "happy":
            return _build_state(
                "playful", "short", "light", "two_bubbles",
                should_ask=(len(text) > 8),
                anti_patterns=["严肃分析", "长篇大论", "把玩笑解释成道理"],
                style_hint="轻松自然，可以接梗或轻吐槽。不要突然严肃。",
                reason="轻松氛围",
            )

        # ── 3. 冷场恢复 ──
        cold = classify_cold_reply(text, recent_dialogue)
        if cold["type"] != "not_cold" and cold["confidence"] >= 0.7:
            should_ask = _decide_ask_for_cold(cold["type"], consecutive_questions)
            ask_type = _decide_ask_type_for_cold(cold["type"])
            style = _style_for_cold(cold["type"], text)

            return _build_state(
                "cold_recovery", "short", ask_type, "two_bubbles",
                should_ask=should_ask,
                anti_patterns=["长篇分析", "空泛追问", "连续追问"],
                style_hint=style,
                reason=f"冷场信号: {cold['type']}",
            )

        # ── 3. 深度困惑/迷茫 → deepening ──
        if _DEEP_CONFUSION.search(text) or (
            emotion in ("sad", "anxious", "lonely") and intensity in ("high", "mid")
            and len(text) > 15
        ):
            return _build_state(
                "deepening", "normal", "emotion", "mixed",
                should_ask=True,
                anti_patterns=["鸡汤", "说教", "列1.2.3.", "'我理解你'"],
                style_hint=(
                    "用户表达深层困惑。先说出问题核心，再给一个小角度。"
                    "不急着给方案，不灌鸡汤。一句话接住情绪，然后轻轻落到具体的事上。"
                ),
                should_use_memory=bool(mp.get("should_use_memory")),
                reason="深层困惑/迷茫信号",
            )

        # ── 4. 情绪需求 → comforting ──
        if emotion in ("sad", "anxious", "angry", "lonely") and intensity in ("high", "mid"):
            return _build_state(
                "comforting", "short", "emotion", "mixed",
                should_ask=True,
                anti_patterns=["说教", "反驳", "'你应该'", "解决", "步骤"],
                style_hint=(
                    "先接住情绪——说出对方可能真正难受的点。"
                    "不急着讲道理或给方案。一句话就够了，然后轻轻落到具体的事上。"
                    "不要空泛鸡汤，不要强行正能量。"
                ),
                should_use_memory=bool(mp.get("should_use_memory")),
                reason="情绪需求",
            )

        # ── 5. 任务/活动陈述 → answering ──
        if _has_task_mention(text):
            return _build_state(
                "answering", "normal", "specific", "paragraph",
                should_ask=(len(text) > 6),
                anti_patterns=["跑题"],
                style_hint="用户提到在做的事。自然接住，可以关心一下进展。不要长篇分析。",
                should_use_memory=bool(mp.get("should_use_memory")),
                reason="任务/活动陈述",
            )

        # ── 6. 延续对话 ──
        if _CONTINUING_SIGNAL.search(text) or mp.get("memory_need_type") == "continuation_query":
            return _build_state(
                "answering", "normal", "specific", "paragraph",
                should_ask=(len(text) > 10),
                anti_patterns=["反复提'上次'"],
                style_hint="用户在延续之前的话题。自然接住，不要重新自我介绍。",
                should_use_memory=True,
                reason="延续对话",
            )

        # ── 7. 问题求助 → problem_solving ──
        if _PROBLEM_SOLVING_SIGNAL.search(text) and len(text) > 6:
            return _build_state(
                "problem_solving", "rich", "clarify", "steps",
                should_ask=(len(text) < 40),
                anti_patterns=["过度陪聊", "空泛安慰", "不相关闲聊"],
                style_hint=(
                    "用户是来求助的，优先给清晰步骤。"
                    "不要过度陪聊或安慰。如果信息不够，只问一个具体澄清问题。"
                    "不要用'你觉得呢'这种空问题。"
                ),
                should_use_memory=bool(mp.get("should_use_memory")),
                reason="问题求助信号",
            )

        # ── 8. 较长消息 → answering ──
        if len(text) > 30:
            return _build_state(
                "answering", "normal", "specific", "paragraph",
                should_ask=(len(text) > 40),
                anti_patterns=["跑题", "空泛回应"],
                style_hint="用户说了较多内容，认真回应核心点。不要只回一句。",
                should_use_memory=bool(mp.get("should_use_memory")),
                reason="较长消息",
            )

        # ── 9. 默认：普通闲聊 ──
        return _build_state(
            "casual_chat", "short", "light", "two_bubbles",
            should_ask=(len(text) > 10 and consecutive_questions < 1),
            anti_patterns=["客服腔", "长篇大论"],
            style_hint="像朋友聊天。可以轻松接话，不要像客服。",
            reason="默认闲聊",
        )

    except Exception:
        return _build_state(
            "casual_chat", "short", "none", "two_bubbles",
            reason="error_fallback",
        )


def _has_task_mention(text: str) -> bool:
    """检测用户是否在主动提及正在做的事/项目（非问题求助，非闲聊）。"""
    patterns = [
        r'我在(?:准备|做|搞|弄|写|画|学|练|参加|报名|备考|赶)',
        r'我(?:最近|这几天|最近几天)(?:在|一直)',
        r'我(?:正在|还在)(?:做|弄|写|画|准备)',
        r'(?:比赛|作业|项目|考试|论文|毕设|大创|面试|实习)',
    ]
    return any(re.search(p, text) for p in patterns)


def _build_state(
    state: str,
    depth: str,
    ask_type: str = "none",
    reply_shape: str = "two_bubbles",
    should_ask: bool = False,
    should_use_memory: bool = False,
    should_share_self: bool = False,
    anti_patterns: List[str] = None,
    style_hint: str = "",
    reason: str = "",
) -> dict:
    return {
        "state": state,
        "depth": depth,
        "should_ask": should_ask,
        "ask_type": ask_type,
        "should_use_memory": should_use_memory,
        "should_share_self": should_share_self,
        "reply_shape": reply_shape,
        "anti_patterns": anti_patterns or [],
        "style_hint": style_hint,
        "reason": reason,
    }


def _decide_ask_for_cold(cold_type: str, consecutive_questions: int) -> bool:
    """冷场时是否追问。"""
    if consecutive_questions >= 2:
        return False
    if cold_type in ("topic_end", "low_energy"):
        return False
    if cold_type in ("acknowledgement", "passive_agree"):
        return False
    if cold_type == "unsure":
        return True  # 给选择题
    if cold_type == "awkward_laugh":
        return False  # 接梗就行
    return False


def _decide_ask_type_for_cold(cold_type: str) -> str:
    """冷场时的追问类型。"""
    mapping = {
        "unsure": "choice",
        "passive_agree": "choice",
        "acknowledgement": "none",
        "low_energy": "none",
        "awkward_laugh": "light",
        "topic_end": "none",
        "complaint_style": "none",
    }
    return mapping.get(cold_type, "none")


def _style_for_cold(cold_type: str, text: str) -> str:
    """冷场时的风格提示。"""
    templates = {
        "unsure": (
            "用户不确定/没想法。给两个具体选择，不要问'你怎么想'。"
            "选项要具体、可操作。"
        ),
        "acknowledgement": (
            "用户只是确认一下。补一句有信息量的话，然后自然收尾。不追问。"
        ),
        "passive_agree": (
            "用户无所谓/都行。帮用户推进下一步，给一个明确的建议。"
            "不要停在'那好吧'这种。"
        ),
        "low_energy": (
            "用户累了/没精力。降低强度，更短更温柔。不给任务、不给多选项。"
        ),
        "awkward_laugh": (
            "用户只是发了个表情/哈哈。接梗或轻吐槽，不突然长篇分析。"
        ),
        "topic_end": (
            "用户想结束话题。自然收尾，不强行续命。回复要短。"
        ),
        "complaint_style": (
            "用户对回复风格不满。调整语气，更随意自然，更像真人聊天。"
        ),
        "short_generic": (
            "用户回复很短。先接住，不急着分析。可以轻微推进话题。"
        ),
    }
    return templates.get(cold_type, "用户回复较短。简短接住即可。")


# ╔═══════════════════════════════════════════╗
# ║    第五部分 · 快捷工具函数                    ║
# ╚═══════════════════════════════════════════╝

def is_ending_state(state: dict) -> bool:
    return state.get("state") == "ending"


def is_problem_solving(state: dict) -> bool:
    return state.get("state") == "problem_solving"


def needs_deep_reply(state: dict) -> bool:
    return state.get("depth") in ("rich", "deep")


# ╔═══════════════════════════════════════════╗
# ║    第六部分 · 模拟测试                       ║
# ╚═══════════════════════════════════════════╝

def run_depth_tests():
    """模拟测试 conversation_depth 核心逻辑。"""
    print("=" * 60)
    print("  conversation_depth 测试")
    print("=" * 60)

    test_cases = [
        # (消息, 情绪, 连续追问数, 冷场计数, 期望state, 期望depth, 期望should_ask)
        ("哈哈哈哈", "neutral", 0, 0, "playful", "short", False),
        ("嗯", "neutral", 0, 0, "cold_recovery", "short", False),
        ("不知道", "neutral", 0, 0, "cold_recovery", "short", True),
        ("我最近有点迷茫", "sad", 0, 0, "deepening", "normal", True),
        ("我膝盖肿痛怎么办", "neutral", 0, 0, "problem_solving", "rich", True),
        ("这个 Blender 贴图怎么连", "neutral", 0, 0, "problem_solving", "rich", True),
        ("算了不聊了", "neutral", 0, 0, "ending", "tiny", False),
        ("在吗", "neutral", 0, 0, "casual_chat", "short", False),
        ("你说得太客服了", "neutral", 0, 0, "cold_recovery", "short", False),
        ("我最近在准备比赛", "neutral", 0, 0, "answering", "normal", True),
    ]

    passed = 0
    failed = 0

    for msg, emotion, cons_q, cold_cnt, exp_state, exp_depth, exp_ask in test_cases:
        emo = {"primary_emotion": emotion, "intensity": "mid" if emotion != "neutral" else "low"}
        state = detect_conversation_state(
            user_text=msg,
            emotion_result=emo,
            consecutive_questions=cons_q,
            cold_signal_count=cold_cnt,
        )
        actual_state = state["state"]
        actual_depth = state["depth"]
        actual_ask = state["should_ask"]

        state_ok = actual_state == exp_state
        depth_ok = actual_depth == exp_depth
        ask_ok = actual_ask == exp_ask

        if state_ok and depth_ok and ask_ok:
            print(f"  [OK] [{actual_state:16s}] depth={actual_depth:6s} ask={actual_ask}  \"{msg}\"")
            passed += 1
        else:
            issues = []
            if not state_ok:
                issues.append(f"state={actual_state}(exp={exp_state})")
            if not depth_ok:
                issues.append(f"depth={actual_depth}(exp={exp_depth})")
            if not ask_ok:
                issues.append(f"ask={actual_ask}(exp={exp_ask})")
            print(f"  [XX] [{actual_state:16s}] depth={actual_depth:6s} ask={actual_ask}  \"{msg}\"  issues={issues}")
            failed += 1

    print(f"\n  状态检测: {passed}/{passed+failed} 通过")

    # ── 冷场分类测试 ──
    print()
    print("=" * 60)
    print("  冷场分类测试")
    print("=" * 60)

    cold_tests = [
        ("嗯", "acknowledgement"),
        ("好的", "acknowledgement"),
        ("哈哈", "awkward_laugh"),
        ("笑死", "awkward_laugh"),
        ("好累啊不想动", "low_energy"),
        ("不想说了", "low_energy"),
        ("不知道", "unsure"),
        ("不会", "unsure"),
        ("都行", "passive_agree"),
        ("随便", "passive_agree"),
        ("算了不聊了", "topic_end"),
        ("先这样吧", "topic_end"),
        ("你说得太客服了", "complaint_style"),
        ("今天天气不错", "not_cold"),
    ]

    cp = 0
    cf = 0
    for msg, exp_type in cold_tests:
        result = classify_cold_reply(msg)
        actual = result["type"]
        if actual == exp_type:
            print(f"  [OK] [{actual:18s}] \"{msg}\"")
            cp += 1
        else:
            print(f"  [XX] [{actual:18s}] exp={exp_type}  \"{msg}\"")
            cf += 1

    print(f"\n  冷场分类: {cp}/{cp+cf} 通过")

    # ── 追问抑制测试 ──
    print()
    print("=" * 60)
    print("  追问抑制测试")
    print("=" * 60)

    # 连续2轮追问 → 应抑制
    assert should_suppress_question(consecutive_questions=2), "2轮追问应抑制"
    print("  [OK] 连续2轮追问 → 抑制")

    # 连续1轮 → 不抑制
    assert not should_suppress_question(consecutive_questions=1), "1轮追问不应抑制"
    print("  [OK] 连续1轮追问 → 不抑制")

    # 低能量 → 抑制
    assert should_suppress_question(
        recent_dialogue="对方: 好累，不想说了",
        consecutive_questions=0,
    ), "低能量应抑制"
    print("  [OK] 用户低能量 → 抑制追问")

    # ── 推进动作测试 ──
    print()
    print("=" * 60)
    print("  推进动作测试")
    print("=" * 60)

    action_tests = [
        ("answering", "answer_directly"),
        ("problem_solving", "next_step"),
        ("comforting", "catch_emotion"),
        ("deepening", "add_new_angle"),
        ("playful", "play_along"),
        ("ending", "natural_close"),
        ("cold_recovery", "give_options"),
        ("casual_chat", "play_along"),
    ]
    ap = 0
    af = 0
    for state_name, exp_action in action_tests:
        action = choose_progress_action(state_name)
        if action == exp_action:
            print(f"  [OK] {state_name:20s} → {action}")
            ap += 1
        else:
            print(f"  [XX] {state_name:20s} → {action} (exp={exp_action})")
            af += 1
    print(f"\n  推进动作: {ap}/{ap+af} 通过")

    print()
    print("=" * 60)
    print(f"  全部完成")
    print("=" * 60)


if __name__ == "__main__":
    run_depth_tests()
