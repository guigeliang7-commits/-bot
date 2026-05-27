"""
小安主动续聊策略层 v1.0
======================
纯规则决策——选择主动发送的意图、频率、深度。

与已有模块联动:
  - memory_router.py → memory_packet 提供任务/open_loop/情绪/话题
  - conversation_depth.py → 冷场补救风格
  - relationship.py → 关系等级控制频率

所有函数 try/except 兜底。
"""

import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple


# ╔═══════════════════════════════════════════╗
# ║       第一部分 · 离开信号检测                 ║
# ╚═══════════════════════════════════════════╝

# 明确离开 — 不主动打扰
_LEAVE_EXPLICIT = re.compile(
    r'(?:睡了|晚安|拜拜|先忙|回头聊|等会|先走了|'
    r'上课|开会|吃饭去|有事先撤|先下了|先去忙|'
    r'写作业去|考试去|练车去|出门|下了|离线|'
    r'休息|睡觉|困了先睡|先休息)',
    re.IGNORECASE,
)

# 模糊离开 — 降低主动频率但不完全禁止
_LEAVE_SOFT = re.compile(
    r'(?:我忙一会|先干活|赶工|忙完|做完再|'
    r'我处理一下|先弄完|回头找你|晚点聊|过会说)',
    re.IGNORECASE,
)

# 强烈拒绝 — 绝对不打扰
_LEAVE_REJECT = re.compile(
    r'(?:别找我|不想聊|让我静静|别烦我|'
    r'别再发了|你好烦|别吵|不想说话)',
    re.IGNORECASE,
)


def classify_user_away(text: str) -> dict:
    """
    判断用户是否表达了离开/拒绝意图。
    返回: {"is_away": bool, "level": "none"|"soft"|"explicit"|"reject", "reason": str}
    """
    try:
        text = (text or "").strip()
        if not text:
            return {"is_away": False, "level": "none", "reason": ""}

        if _LEAVE_REJECT.search(text):
            return {"is_away": True, "level": "reject",
                    "reason": "用户明确拒绝聊天"}

        if _LEAVE_EXPLICIT.search(text):
            return {"is_away": True, "level": "explicit",
                    "reason": "用户明确表示要离开"}

        if _LEAVE_SOFT.search(text):
            return {"is_away": True, "level": "soft",
                    "reason": "用户表示在忙"}

        return {"is_away": False, "level": "none", "reason": ""}

    except Exception:
        return {"is_away": False, "level": "none", "reason": ""}


# ╔═══════════════════════════════════════════╗
# ║      第二部分 · 频率和限制                    ║
# ╚═══════════════════════════════════════════╝

# 关系 → (每天最多主动次数, 最小间隔秒数)
_PROACTIVE_LIMITS = {
    "stranger":     (0, 99999),
    "acquaintance": (0, 99999),
    "familiar":     (1, 1200),    # 20分钟
    "close":        (2, 900),     # 15分钟
    "intimate":     (3, 600),     # 10分钟
    "special":      (3, 480),     # 8分钟
}


def get_daily_proactive_limit(rel_level: str) -> Tuple[int, int]:
    """返回 (每日最大次数, 最小间隔秒数)。"""
    return _PROACTIVE_LIMITS.get(rel_level, (0, 99999))


def get_length_guide(depth: str, is_group: bool = False) -> dict:
    """
    主动消息长度控制。
    返回: {"min_chars": int, "max_chars": int, "max_questions": int}
    """
    if is_group:
        return {"min_chars": 8, "max_chars": 30, "max_questions": 0}

    guides = {
        "tiny":   {"min_chars": 10, "max_chars": 25, "max_questions": 0},
        "short":  {"min_chars": 25, "max_chars": 80, "max_questions": 1},
        "normal": {"min_chars": 80, "max_chars": 150, "max_questions": 1},
        "deep":   {"min_chars": 150, "max_chars": 260, "max_questions": 1},
    }
    return guides.get(depth, guides["short"])


# ╔═══════════════════════════════════════════╗
# ║     第三部分 · 意图选择                      ║
# ╚═══════════════════════════════════════════╝

# 任务/跟进关键词
_TASK_KEYWORDS = re.compile(
    r'(?:作业|比赛|项目|考试|论文|毕设|作品集|'
    r'GGAC|概念设计|建模|渲染|提交|截止|DDL|deadline|'
    r'任务|进度|报名|面试|实习|准备)'
)

# 情绪关键词
_EMOTION_KEYWORDS = re.compile(
    r'(?:焦虑|压力|崩溃|难过|伤心|迷茫|孤独|'
    r'烦躁|郁闷|丧|低落|撑不住|受不了|'
    r'不开心|心情不好|状态差)'
)

# 活跃话题关键词
_ACTIVE_TOPIC_KW = re.compile(
    r'(?:Blender|Maya|GGAC|AI|画画|绘画|'
    r'设计|建模|渲染|比赛|作业|简历|面试|'
    r'概念设计|角色设计|场景|作品集|'
    r'Python|代码|编程|前端|后端|游戏|'
    r'音乐|视频|剪辑|摄影|小说|写作)'
)


def choose_proactive_intent(
    uid: str = "",
    sid: str = "",
    rel_level: str = "",
    gap_min: int = 0,
    recent_dialogue: str = "",
    latest_topic: str = "",
    memory_packet: Optional[dict] = None,
    emotion_context: Optional[dict] = None,
    last_user_text: str = "",
    last_bot_text: str = "",
    is_group: bool = False,
    proactive_count_today: int = 0,
) -> dict:
    """
    选择主动续聊意图。

    返回:
      {"intent": str, "should_send": bool, "depth": str,
       "reason": str, "risk": str, "max_chars": int,
       "allow_question": bool, "focus": str}
    """
    try:
        mp = memory_packet or {}
        emotion = emotion_context or {}

        # ── 0a. 群聊不主动 ──
        if is_group:
            return _intent("no_send", False, depth="tiny",
                          reason="群聊不主动发送", risk="none")

        # ── 0b. 关系不够 → 不主动 ──
        if rel_level in ("stranger", "acquaintance"):
            return _intent("no_send", False, depth="tiny",
                          reason="关系不够亲密", risk="none")

        # ── 0c. 当日超限 ──
        daily_max, _ = get_daily_proactive_limit(rel_level)
        if proactive_count_today >= daily_max:
            return _intent("no_send", False, depth="tiny",
                          reason=f"当日已主动{proactive_count_today}次", risk="none")

        # ── 1. 用户离开信号 ──
        away = classify_user_away(last_user_text)
        if away["level"] == "reject":
            return _intent("no_send", False, depth="tiny",
                          reason=away["reason"], risk="high")
        if away["level"] == "explicit":
            return _intent("no_send", False, depth="tiny",
                          reason=away["reason"], risk="high")
        if away["level"] == "soft":
            # 软离开：可以等更久，但不完全禁止
            if gap_min < 60:
                return _intent("no_send", False, depth="tiny",
                              reason=away["reason"], risk="medium")

        # ── 2. 检查 memory_packet 里的 open_loop / task ──
        mp_mems = mp.get("relevant_memories", []) + mp.get("recent_episodes", [])
        mp_need_type = mp.get("memory_need_type", "")

        # 检查是否有未完成的任务
        has_open_task = False
        task_detail = ""
        for m in mp_mems:
            content = (m.get("content", "") or m.get("summary", "") or "")
            cat = m.get("category", m.get("_source_type", ""))
            if cat in ("task", "open_loop") or _TASK_KEYWORDS.search(content):
                has_open_task = True
                task_detail = content[:80]
                break

        # 检查是否有情绪记录
        has_recent_emotion = False
        emotion_label = ""
        for m in mp_mems:
            content = (m.get("content", "") or "")
            cat = m.get("category", "")
            if cat == "emotion" or _EMOTION_KEYWORDS.search(content):
                has_recent_emotion = True
                m_emotion = _EMOTION_KEYWORDS.search(content)
                if m_emotion:
                    emotion_label = m_emotion.group(0)
                break

        # 也检查最近对话中的情绪
        if not has_recent_emotion:
            emo_match = _EMOTION_KEYWORDS.search(recent_dialogue)
            if emo_match:
                has_recent_emotion = True
                emotion_label = emo_match.group(0)

        # ── 2a. 任务跟进优先 ──
        if has_open_task and gap_min >= 15:
            return _intent(
                "task_followup", True, depth="short",
                reason=f"用户有未完成任务: {task_detail[:40]}",
                risk="low",
                allow_question=True,
                focus=task_detail,
            )

        # ── 2b. 情绪关怀 ──
        if has_recent_emotion and gap_min >= 10:
            depth = "normal" if rel_level in ("intimate", "special") else "short"
            return _intent(
                "emotional_checkin", True, depth=depth,
                reason=f"用户最近情绪: {emotion_label}",
                risk="low",
                allow_question=False,
                focus=emotion_label,
            )

        # ── 2c. 话题延续 ──
        has_active_topic = False
        topic_text = ""
        if latest_topic and _ACTIVE_TOPIC_KW.search(latest_topic):
            has_active_topic = True
            topic_text = latest_topic
        if not has_active_topic and recent_dialogue:
            topic_match = _ACTIVE_TOPIC_KW.search(recent_dialogue)
            if topic_match:
                has_active_topic = True
                topic_text = topic_match.group(0)

        if has_active_topic and gap_min >= 12:
            return _intent(
                "continue_topic", True, depth="short",
                reason=f"最近在聊: {topic_text[:40]}",
                risk="low",
                allow_question=True,
                focus=topic_text,
            )

        # ── 2d. 话题桥接 ──
        # 从旧话题自然转新话题（有历史话题但不够活跃）
        if (latest_topic or mp_mems) and gap_min >= 25:
            return _intent(
                "topic_bridge", True, depth="short",
                reason="有历史话题，可以桥接",
                risk="medium",
                allow_question=True,
                focus=latest_topic or "最近聊过的",
            )

        # ── 2x. 零上下文保护 ──
        # 没有任何话题/记忆/对话上下文 + 关系不够近 → 不发
        has_any_context = bool(latest_topic or mp_mems or recent_dialogue.strip())
        if not has_any_context and rel_level == "familiar":
            return _intent("no_send", False, depth="tiny",
                          reason="无上下文+familiar，不适合主动", risk="none")

        # ── 2e. 轻戳（长时间无话题，先轻戳，不发长篇） ──
        if gap_min >= 35 and rel_level in ("close", "intimate", "special"):
            return _intent(
                "playful_ping", True, depth="tiny",
                reason="长时间没动静，轻戳一下",
                risk="medium",
                allow_question=False,
            )

        # ── 2f. 有内容的话题分享 ──
        if gap_min >= 25 and rel_level in ("close", "intimate", "special"):
            return _intent(
                "casual_share", True, depth="short",
                reason="熟人，可以轻日常分享",
                risk="medium",
                allow_question=False,
            )

        # ── 3. 不发送 ──
        return _intent("no_send", False, depth="tiny",
                      reason="不符合任何主动条件", risk="none")

    except Exception:
        return _intent("no_send", False, depth="tiny",
                      reason="error_fallback", risk="none")


def _intent(
    intent: str, should_send: bool, depth: str = "short",
    reason: str = "", risk: str = "low",
    allow_question: bool = False, focus: str = "",
) -> dict:
    length = get_length_guide(depth)
    return {
        "intent": intent,
        "should_send": should_send,
        "depth": depth,
        "reason": reason,
        "risk": risk,
        "max_chars": length["max_chars"],
        "min_chars": length["min_chars"],
        "max_questions": length["max_questions"],
        "allow_question": allow_question,
        "focus": focus,
    }


# ╔═══════════════════════════════════════════╗
# ║     第四部分 · 冷场补救                       ║
# ╚═══════════════════════════════════════════╝

_COLD_AFTER_PROACTIVE = re.compile(
    r'^(?:嗯+|哦+|噢+|额|哈哈|呵呵|好|行|ok|OK|Ok|'
    r'还行|好吧|行吧|不知道|不会|不懂|随便|都行|'
    r'可以|可以啊|可以吧|算了吧|'
    r'知道了|明白了|懂了|6|666|'
    r'。[^a-zA-Z]{0,2}|！[^a-zA-Z]{0,2}|\?[^a-zA-Z]{0,2})+$',
    re.IGNORECASE,
)

_TOPIC_END_SIGNAL = re.compile(
    r'(?:算了|不聊了|先这样|就到这|不说了|'
    r'想睡了|困了|累了先歇)'
)


def handle_proactive_cold_reply(
    uid: str = "",
    sid: str = "",
    user_text: str = "",
    last_proactive_intent: str = "",
    recent_dialogue: str = "",
    proactive_rescue_used: bool = False,
    consecutive_cold: int = 0,
) -> dict:
    """
    处理主动续聊后的用户短回复。

    返回:
      {"should_rescue": bool, "rescue_style": str, "reason": str,
       "max_once": bool, "depth": str}
    """
    try:
        text = (user_text or "").strip()

        # ── 已经救过一次，不再救 ──
        if proactive_rescue_used:
            return _rescue(False, "none", "已补救过一次", True)

        # ── 用户明显不想聊 → 不救 ──
        if _TOPIC_END_SIGNAL.search(text):
            return _rescue(False, "none", "用户想结束话题", True)

        # ── 不是冷回复 → 不救 ──
        if not _COLD_AFTER_PROACTIVE.match(text):
            return _rescue(False, "none", "不是冷回复", True)

        # ── 根据上次意图选择补救风格 ──
        rescue_map = {
            "task_followup":    ("give_options", "short",
                                "给一个小下一步，降低压力"),
            "emotional_checkin": ("catch_emotion", "tiny",
                                 "降低压力，陪着即可"),
            "continue_topic":   ("give_options", "short",
                                "给一个具体角度，不空泛"),
            "topic_bridge":     ("give_options", "short",
                                "换个轻松角度"),
            "playful_ping":     ("play_along", "tiny",
                                "接梗，不严肃"),
            "casual_share":     ("play_along", "tiny",
                                "轻回应，不追问"),
            "cold_rescue":      ("none", "tiny",
                                "已救过一次，不强救"),
        }

        style, depth, reason = rescue_map.get(
            last_proactive_intent,
            ("give_options", "short", "用户短回复，给一个轻推"),
        )

        # 连续冷场 ≥ 2 → 不救
        if consecutive_cold >= 2:
            return _rescue(False, "none", "连续冷场，不再救", True)

        return _rescue(True, style, reason, True, depth)

    except Exception:
        return _rescue(False, "none", "error_fallback", True)


def _rescue(should: bool, style: str, reason: str, max_once: bool = True,
            depth: str = "short") -> dict:
    return {
        "should_rescue": should,
        "rescue_style": style,
        "reason": reason,
        "max_once": max_once,
        "depth": depth,
    }


# ╔═══════════════════════════════════════════╗
# ║     第五部分 · 状态管理                      ║
# ╚═══════════════════════════════════════════╝

def ensure_proactive_state(st: dict) -> dict:
    """兼容旧 active 结构，补全 proactive 字段。"""
    defaults = {
        "last_proactive_intent": "",
        "last_proactive_at": 0,
        "last_proactive_text": "",
        "proactive_rescue_used": False,
        "proactive_day": datetime.now().strftime("%Y-%m-%d"),
        "proactive_count": 0,
        "proactive_stage": 0,
    }
    for key, val in defaults.items():
        st.setdefault(key, val)

    # 每天重置计数
    today = datetime.now().strftime("%Y-%m-%d")
    if st.get("proactive_day") != today:
        st["proactive_day"] = today
        st["proactive_count"] = 0
        st["proactive_rescue_used"] = False

    return st


def record_proactive_send(st: dict, intent: str, text: str):
    """记录一次主动发送成功。"""
    ensure_proactive_state(st)
    st["last_proactive_intent"] = intent
    st["last_proactive_at"] = __import__("time").time()
    st["last_proactive_text"] = text[:160]
    st["proactive_count"] = st.get("proactive_count", 0) + 1
    st["proactive_rescue_used"] = False


def record_proactive_rescue(st: dict):
    """记录一次冷场补救。"""
    ensure_proactive_state(st)
    st["proactive_rescue_used"] = True


# ╔═══════════════════════════════════════════╗
# ║     第六部分 · prompt 构建                   ║
# ╚═══════════════════════════════════════════╝

def build_proactive_prompt_context(
    name: str,
    rel_level: str,
    gap_min: int,
    intent_info: dict,
    recent_dialogue: str = "",
    latest_topic: str = "",
    memory_context_block: str = "",
) -> str:
    """
    构建主动续聊用的 prompt 上下文（送给 LLM）。
    可以作为 system prompt 的一部分或 user prompt 的引导。
    """
    intent = intent_info.get("intent", "casual_share")
    depth = intent_info.get("depth", "short")
    focus = intent_info.get("focus", "")
    max_chars = intent_info.get("max_chars", 80)
    max_q = intent_info.get("max_questions", 1)

    rel_map = {
        "familiar": "有一定交流", "close": "挺熟的", "intimate": "很熟了",
        "special": "最亲近的人", "stranger": "不熟",
    }
    rel_desc = rel_map.get(rel_level, "有一定交流")

    intent_descriptions = {
        "task_followup": (
            f"对方最近有任务/项目。自然跟进一下，不要像检查作业。"
            f"可以问一句进展，但不要给压力。相关: {focus}"
        ),
        "emotional_checkin": (
            f"对方最近情绪不太好。轻轻关心一下，不逼问。"
            f"先让对方感觉你在，不是来解决问题的。"
        ),
        "continue_topic": (
            f"对方最近在聊{focus}。像朋友接着聊，不重新介绍话题。"
            f"自然提一个和这个话题相关的角度或问题。"
        ),
        "topic_bridge": (
            f"之前聊过{focus}。可以从这个话题自然带到一个轻松的新角度。"
        ),
        "casual_share": (
            "像朋友分享日常。可以提一个轻松观察，或者假装刚想到什么。"
        ),
        "playful_ping": (
            "轻轻戳一下。像突然想起对方。10-25字，不追问。"
        ),
        "cold_rescue": (
            "用户刚才回了很短。补救一下：给一个具体方向或轻吐槽。"
            "不要只说'哈哈'，要有内容。"
        ),
    }

    intent_hint = intent_descriptions.get(intent, intent_descriptions["casual_share"])

    lines = [
        "【主动续聊要求】",
        "- 你是在主动找对方聊天，不是回答问题。",
        "- 不要像客服，不要像通知。",
        "- 优先接上最近话题或未完成任务。",
        "- 如果对方刚才明确离开，不要发送。",
        "- 不要频繁说'在吗'。",
        "- 不要连续追问。",
        f"- 对话框长度控制在{max_chars}字以内。",
        f"- 最多{max_q}个问句。",
        f"- {intent_hint}",
    ]

    if memory_context_block:
        lines.append(f"\n{memory_context_block}")

    prompt = (
        f"对方：{name}\n"
        f"关系：{rel_desc}\n"
        f"距上次发消息：{gap_min}分钟\n"
        f"最近话题：{latest_topic or '无'}\n"
    )

    if recent_dialogue:
        prompt += f"\n最近对话：\n{recent_dialogue[-400:]}"

    prompt += f"\n\n{' '.join(lines)}"
    return prompt


# ╔═══════════════════════════════════════════╗
# ║    第七部分 · 模拟测试                       ║
# ╚═══════════════════════════════════════════╝

def run_strategy_tests():
    """模拟测试 proactive_strategy 核心逻辑。"""
    print("=" * 60)
    print("  proactive_strategy 测试")
    print("=" * 60)

    # ── 1. 离开信号 ──
    print("\n── 离开信号检测 ──")
    away_tests = [
        ("我要去上课了", "explicit"),
        ("晚安", "explicit"),
        ("睡了拜拜", "explicit"),
        ("我先忙一会", "explicit"),  # 含"先忙"
        ("过会说", "soft"),
        ("别烦我", "reject"),
        ("今天天气不错", "none"),
        ("嗯", "none"),
    ]
    ap = af = 0
    for msg, expected in away_tests:
        r = classify_user_away(msg)
        ok = r["level"] == expected
        if ok: ap += 1
        else: af += 1
        status = "OK" if ok else "XX"
        print(f"  [{status:2s}] {r['level']:10s} \"{msg[:30]}\"")
    print(f"  离开检测: {ap}/{ap+af}")

    # ── 2. 意图选择 ──
    print("\n── 意图选择 ──")
    intent_tests = [
        # (rel, gap, last_user, topic, memories, expected_intent)
        ("close", 20, "", "", [], "no_send"),  # 无上下文
        ("stranger", 30, "", "", [], "no_send"),  # 陌生关系
        ("close", 20, "我要去上课了", "", [], "no_send"),  # 离开信号
        ("close", 20, "", "GGAC比赛",
         [{"content": "明天交作业", "category": "open_loop"}],
         "task_followup"),  # 任务跟进
        ("close", 15, "", "",
         [{"content": "最近好焦虑", "category": "emotion"}],
         "emotional_checkin"),  # 情绪关怀
        ("close", 20, "", "Blender贴图", [], "continue_topic"),  # 话题延续
        ("intimate", 35, "", "", [], "playful_ping"),  # 长时间无动静
        ("close", 30, "", "", [], "casual_share"),  # 中等间隔
    ]
    ip = iif = 0
    for rel, gap, last_user, topic, mems, exp in intent_tests:
        mp = {"relevant_memories": mems, "recent_episodes": [],
              "should_use_memory": bool(mems), "memory_need_type": ""}
        r = choose_proactive_intent(
            rel_level=rel, gap_min=gap, last_user_text=last_user,
            latest_topic=topic, memory_packet=mp,
            recent_dialogue=(mems[0]["content"] if mems else ""),
        )
        ok = r["intent"] == exp
        if ok: ip += 1
        else: iif += 1
        status = "OK" if ok else "XX"
        print(f"  [{status:2s}] [{r['intent']:18s}] rel={rel} gap={gap}m  (exp={exp})")
    print(f"  意图选择: {ip}/{ip+iif}")

    # ── 3. 冷场补救 ──
    print("\n── 冷场补救 ──")
    rescue_tests = [
        ("哈哈", "task_followup", False, True, "give_options"),
        ("算了不聊了", "continue_topic", False, False, "none"),
        ("嗯", "emotional_checkin", False, True, "catch_emotion"),
        ("哈哈", "", True, False, "none"),  # 已救过一次
        ("还行", "playful_ping", False, True, "play_along"),
        ("不知道", "task_followup", False, True, "give_options"),
        ("今天做了什么", "", False, False, "none"),  # 不是冷回复
    ]
    rp = rf = 0
    for msg, last_intent, used, exp_rescue, exp_style in rescue_tests:
        r = handle_proactive_cold_reply(
            user_text=msg,
            last_proactive_intent=last_intent,
            proactive_rescue_used=used,
        )
        rescue_ok = r["should_rescue"] == exp_rescue
        style_ok = r["rescue_style"] == exp_style if exp_rescue else True
        ok = rescue_ok and style_ok
        if ok: rp += 1
        else: rf += 1
        status = "OK" if ok else "XX"
        print(f"  [{status:2s}] rescue={r['should_rescue']} style={r['rescue_style']:15s} "
              f"intent={last_intent:16s} \"{msg[:20]}\"")
    print(f"  冷场补救: {rp}/{rp+rf}")

    # ── 4. 频率限制 ──
    print("\n── 频率限制 ──")
    # close 关系 每天最多2次
    r = choose_proactive_intent(rel_level="close", gap_min=20, proactive_count_today=2,
                                recent_dialogue="Blender贴图怎么连",
                                latest_topic="Blender贴图")
    assert not r["should_send"], "超限应不发"
    print("  [OK] close 当天已发2次 → 不发送")

    # familiar 关系 每天最多1次
    r = choose_proactive_intent(rel_level="familiar", gap_min=30, proactive_count_today=1)
    assert not r["should_send"], "familiar超限应不发"
    print("  [OK] familiar 当天已发1次 → 不发送")

    # ── 5. 长度控制 ──
    print("\n── 长度控制 ──")
    for depth, exp_max in [("tiny", 25), ("short", 80), ("normal", 150), ("deep", 260)]:
        g = get_length_guide(depth)
        ok = "OK" if g["max_chars"] == exp_max else "XX"
        print(f"  [{ok:2s}] {depth:6s} → max={g['max_chars']}")

    # ── 6. 状态管理 ──
    print("\n── 状态管理 ──")
    st = {}
    ensure_proactive_state(st)
    assert st["proactive_count"] == 0
    assert not st["proactive_rescue_used"]
    print("  [OK] 空状态补全默认值")

    record_proactive_send(st, "task_followup", "test message")
    assert st["proactive_count"] == 1
    assert st["last_proactive_intent"] == "task_followup"
    print("  [OK] 记录主动发送")

    record_proactive_rescue(st)
    assert st["proactive_rescue_used"]
    print("  [OK] 记录冷场补救")

    print()
    print("=" * 60)
    print("  [OK] 全部测试完成")
    print("=" * 60)


if __name__ == "__main__":
    run_strategy_tests()
