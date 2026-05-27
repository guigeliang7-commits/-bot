# -*- coding: utf-8 -*-
"""
小安情绪系统（增强版）
特点：
1. 保留原本的关键词/正则匹配框架
2. 增强情绪识别、意图识别、上下文平滑
3. 输出更适合"像人一样回应"的策略信息
4. 仅使用 Python 标准库，可直接运行
"""

import re
import time
import collections
from typing import Dict, List, Tuple, Any


# ============================================================
#  情绪关键词表
# ============================================================

EMOTION_PATTERNS = {
    "happy": {
        "high": [
            r"太好了", r"好开心", r"开心死了", r"太棒了", r"爽爆了",
            r"哈哈哈哈+", r"真的太开心了", r"好快乐", r"爱死了",
        ],
        "mid": [
            r"哈哈+", r"笑死", r"耶", r"爽", r"nice", r"棒",
            r"厉害", r"好耶", r"牛", r"不错", r"可以啊", r"真好",
        ],
        "low": [
            r"嘻嘻", r"嘿嘿", r"还行", r"挺好", r"还不错", r"蛮好",
        ],
    },
    "sad": {
        "high": [
            r"不想活", r"绝望", r"崩溃", r"受不了了", r"想死",
            r"活着没意思", r"撑不住了", r"我真的不行了",
        ],
        "mid": [
            r"难过", r"伤心", r"哭了", r"破防", r"想哭",
            r"不开心", r"难受", r"心情不好", r"郁闷", r"委屈",
            r"失落", r"好想哭",
        ],
        "low": [
            r"好烦", r"累了", r"好累", r"心累", r"丧",
            r"emo", r"没意思", r"唉", r"提不起劲", r"烦死了",
        ],
    },
    "angry": {
        "high": [
            r"气死", r"妈的", r"艹", r"滚", r"垃圾",
            r"真该死", r"烦死了", r"气炸了",
        ],
        "mid": [
            r"生气", r"恶心", r"离谱", r"什么玩意", r"有病吧",
            r"太过分了", r"真无语",
        ],
        "low": [
            r"无语", r"服了", r"醉了", r"绷不住了",
        ],
    },
    "anxious": {
        "high": [
            r"怎么办", r"完了", r"来不及了", r"慌了",
            r"我是不是完蛋了", r"糟了", r"不知所措",
        ],
        "mid": [
            r"紧张", r"焦虑", r"担心", r"害怕", r"不安",
            r"压力好大", r"怕来不及", r"有点慌",
        ],
        "low": [
            r"有点紧张", r"忐忑", r"心里没底", r"有点怕",
        ],
    },
    "seeking_help": {
        "high": [
            r"救救我", r"快帮我", r"急急急", r"在线等", r"真的不会",
        ],
        "mid": [
            r"怎么办", r"怎么弄", r"帮我", r"求助", r"教我",
            r"怎么做", r"如何", r"为什么", r"不会", r"不懂",
            r"咋办", r"咋弄", r"可以教我吗",
        ],
        "low": [
            r"能帮下我吗", r"想问一下", r"请问", r"方便说说吗",
        ],
    },
    "sharing": {
        "mid": [
            r"你看", r"给你看", r"跟你说", r"告诉你", r"今天我",
            r"刚刚我", r"我发现", r"你知道吗", r"我刚才", r"我今天",
        ],
        "low": [
            r"我跟你讲", r"和你说个事", r"说真的",
        ],
    },
    "flirty": {
        "high": [
            r"喜欢你", r"爱你", r"好想你", r"想抱你", r"想亲你",
        ],
        "mid": [
            r"么么", r"亲亲", r"抱抱", r"宝贝", r"宝宝",
            r"想你了", r"贴贴",
        ],
        "low": [
            r"陪陪我", r"别走嘛",
        ],
    },
    "lonely": {
        "high": [
            r"没人理我", r"只有我一个人", r"我好孤独", r"好空",
        ],
        "mid": [
            r"无聊", r"好无聊", r"陪我", r"在[吗嘛么]",
            r"你在(干嘛|干啥|做什么)", r"有人吗", r"陪陪我",
        ],
        "low": [
            r"有空吗", r"你忙吗", r"想找人说话",
        ],
    },
    "testing": {
        "mid": [
            r"你是(ai|AI|机器人)", r"你是不是(ai|AI|机器人)",
            r"你是谁", r"你是真人吗", r"你会什么", r"你能干嘛",
        ],
    },
    "grateful": {
        "high": [
            r"太谢谢", r"感谢你", r"多亏了你", r"真的谢谢",
            r"帮大忙了", r"你救了我",
        ],
        "mid": [
            r"谢谢", r"谢啦", r"感谢", r"辛苦了", r"麻烦你了",
            r"爱你哦", r"太感谢了",
        ],
        "low": [
            r"收到啦", r"明白了谢谢",
        ],
    },
    "surprised": {
        "high": [
            r"天哪", r"卧槽", r"不可能", r"我靠", r"震惊",
            r"真的假的啊", r"离大谱",
        ],
        "mid": [
            r"真的假的", r"不会吧", r"居然", r"竟然", r"不是吧",
        ],
        "low": [
            r"啊这", r"好家伙",
        ],
    },
}


# ============================================================
#  常量
# ============================================================

INTENSITY_WEIGHT = {
    "high": 3.2,
    "mid": 2.0,
    "low": 1.0,
}

EMOTION_TYPES = {
    "happy", "sad", "angry", "anxious", "flirty",
    "lonely", "grateful", "surprised",
}

INTENT_TYPES = {
    "seeking_help", "sharing", "testing",
}

NEGATION_WORDS = (
    "不", "没", "不是", "并不", "别", "无", "毫不",
)

CRISIS_PATTERNS = [
    r"不想活", r"想死", r"活着没意思", r"不如死了", r"自杀",
    r"轻生", r"结束自己", r"不想继续了", r"撑不住了",
]


# ============================================================
#  全局缓存
# ============================================================

_PATTERN_CACHE = {}


# ============================================================
#  内部工具函数
# ============================================================

def _compile_pattern(pattern):
    if pattern not in _PATTERN_CACHE:
        _PATTERN_CACHE[pattern] = re.compile(pattern, re.IGNORECASE)
    return _PATTERN_CACHE[pattern]


def _normalize_text(text):
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = text.strip()
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", "", text)
    text = text.replace("～", "~")
    text = text.replace("—", "-")
    return text


def _is_negated(text, start_index):
    left = text[max(0, start_index - 6):start_index]
    return any(neg in left for neg in NEGATION_WORDS)


def _find_matches(text, patterns):
    count = 0
    matched = []
    for pattern in patterns:
        regex = _compile_pattern(pattern)
        for m in regex.finditer(text):
            if _is_negated(text, m.start()):
                continue
            count += 1
            matched.append(m.group(0))
    return count, matched


def _get_text_signals(text):
    exclam = text.count("!") + text.count("！")
    ques = text.count("?") + text.count("？")
    ellipsis = text.count("…") + text.count("...")
    laugh = len(re.findall(r"(哈){2,}|(hh){2,}|233+", text.lower()))
    cry = len(re.findall(r"(呜){2,}|(哭)+|qaq|qwq|tt|t_t", text.lower()))
    soft = len(re.findall(r"呀|啦|呢|嘛|呜|唔", text))
    hearts = len(re.findall(r"❤|♥|爱你|么么|抱抱", text))
    return {
        "exclam": float(exclam),
        "ques": float(ques),
        "ellipsis": float(ellipsis),
        "laugh": float(laugh),
        "cry": float(cry),
        "soft": float(soft),
        "hearts": float(hearts),
    }


def _detect_crisis(text):
    hits = []
    for pattern in CRISIS_PATTERNS:
        regex = _compile_pattern(pattern)
        for m in regex.finditer(text):
            hits.append(m.group(0))
    if hits:
        return "high", hits
    return "none", []


def _score_emotions(text):
    scores = {}
    max_level_weight = {}
    matched_patterns = {}
    signals = _get_text_signals(text)

    for emotion, levels in EMOTION_PATTERNS.items():
        total_score = 0.0
        best_weight = 0
        matched_patterns[emotion] = []

        for level, patterns in levels.items():
            w = INTENSITY_WEIGHT.get(level, 1.0)
            count, matched = _find_matches(text, patterns)
            if count > 0:
                level_score = w * min(count, 3) + max(0, count - 1) * (w * 0.35)
                total_score += level_score
                best_weight = max(best_weight, int(round(w)))
                matched_patterns[emotion].extend(matched)

        if emotion == "happy":
            total_score += signals["laugh"] * 0.9 + signals["exclam"] * 0.15 + signals["hearts"] * 0.3
        elif emotion == "sad":
            total_score += signals["cry"] * 1.2 + signals["ellipsis"] * 0.2
        elif emotion == "angry":
            total_score += signals["exclam"] * 0.22
        elif emotion == "anxious":
            total_score += signals["ques"] * 0.18 + signals["ellipsis"] * 0.12
        elif emotion == "seeking_help":
            total_score += signals["ques"] * 0.22
        elif emotion == "flirty":
            total_score += signals["hearts"] * 0.6 + signals["soft"] * 0.08
        elif emotion == "lonely":
            total_score += signals["ellipsis"] * 0.08 + signals["soft"] * 0.05
        elif emotion == "surprised":
            total_score += signals["exclam"] * 0.18 + signals["ques"] * 0.12

        scores[emotion] = round(total_score, 4)
        max_level_weight[emotion] = best_weight

    return scores, max_level_weight, matched_patterns


def _apply_context_smoothing(scores, user_id=None):
    if user_id is None:
        return scores
    history = emotion_tracker.get_recent(user_id, 8)
    if not history:
        return scores
    smoothed = dict(scores)
    recent_primary = [
        item["emotion"]
        for item in history
        if item.get("emotion", "neutral") != "neutral"
    ]
    if recent_primary:
        counter = collections.Counter(recent_primary)
        dominant_emotion, freq = counter.most_common(1)[0]
        if dominant_emotion in smoothed:
            smoothed[dominant_emotion] += min(0.8, freq * 0.12)
    last = history[-1]
    last_primary = last.get("emotion", "neutral")
    if last_primary in smoothed and last_primary != "neutral":
        smoothed[last_primary] += 0.18
    return smoothed


def _pick_primary_emotion(scores):
    emotional_scores = {k: v for k, v in scores.items() if k in EMOTION_TYPES and v > 0}
    if emotional_scores:
        return max(emotional_scores.items(), key=lambda x: x[1])[0]
    non_zero = {k: v for k, v in scores.items() if v > 0}
    if non_zero:
        return max(non_zero.items(), key=lambda x: x[1])[0]
    return "neutral"


def _pick_secondary_emotions(scores, primary):
    ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    result = []
    primary_score = scores.get(primary, 0.0)
    for emotion, score in ordered:
        if emotion == primary:
            continue
        if score <= 0:
            continue
        if primary_score > 0 and score >= primary_score * 0.4:
            result.append(emotion)
        elif score >= 2.0:
            result.append(emotion)
        if len(result) >= 3:
            break
    return result


def _infer_intensity(primary, score, best_weight):
    if primary == "neutral":
        return "neutral"
    if best_weight >= 3 or score >= 6.0:
        return "high"
    if best_weight >= 2 or score >= 3.0:
        return "mid"
    return "low"


def _extract_intents(scores):
    intents = []
    for intent in INTENT_TYPES:
        if scores.get(intent, 0) >= 1.6:
            intents.append(intent)
    if scores.get("seeking_help", 0) >= 3.2 and "seeking_help" not in intents:
        intents.append("seeking_help")
    return intents


def _care_level(primary, intensity, risk_level):
    if risk_level == "high":
        return "urgent"
    if primary in {"sad", "anxious", "lonely"} and intensity == "high":
        return "high"
    if primary in {"sad", "anxious", "lonely", "angry"}:
        return "mid"
    if primary in {"happy", "grateful", "flirty"}:
        return "warm"
    return "normal"


def _build_reply_style(text, primary, intensity, scores, intents, risk_level):
    style = {
        "tone": "natural",
        "warmth": 0.7,
        "validation_first": False,
        "offer_solution": False,
        "ask_followup": True,
        "be_gentle": False,
        "celebrate_with_user": False,
        "avoid_preachy": True,
        "emoji_level": "low",
    }
    if primary in {"sad", "lonely"}:
        style.update({
            "tone": "soft_caring",
            "warmth": 0.98,
            "validation_first": True,
            "offer_solution": "seeking_help" in intents,
            "ask_followup": True,
            "be_gentle": True,
            "emoji_level": "very_low",
        })
    elif primary == "anxious":
        style.update({
            "tone": "calm_reassuring",
            "warmth": 0.95,
            "validation_first": True,
            "offer_solution": True,
            "ask_followup": True,
            "be_gentle": True,
            "emoji_level": "very_low",
        })
    elif primary == "angry":
        style.update({
            "tone": "steady_supportive",
            "warmth": 0.88,
            "validation_first": True,
            "offer_solution": "seeking_help" in intents,
            "ask_followup": True,
            "be_gentle": True,
            "emoji_level": "none",
        })
    elif primary == "happy":
        style.update({
            "tone": "light_joyful",
            "warmth": 0.9,
            "validation_first": False,
            "offer_solution": False,
            "ask_followup": True,
            "celebrate_with_user": True,
            "emoji_level": "mid",
        })
    elif primary == "grateful":
        style.update({
            "tone": "warm_humble",
            "warmth": 0.92,
            "ask_followup": True,
            "emoji_level": "low",
        })
    elif primary == "flirty":
        style.update({
            "tone": "soft_playful",
            "warmth": 0.9,
            "ask_followup": True,
            "emoji_level": "low",
        })
    elif primary == "surprised":
        style.update({
            "tone": "responsive_lively",
            "warmth": 0.82,
            "ask_followup": True,
            "emoji_level": "low",
        })
    if "seeking_help" in intents:
        style["offer_solution"] = True
        style["ask_followup"] = True
    if "testing" in intents:
        style["tone"] = "clear_honest"
    if risk_level == "high":
        style.update({
            "tone": "serious_supportive",
            "warmth": 1.0,
            "validation_first": True,
            "offer_solution": False,
            "ask_followup": True,
            "be_gentle": True,
            "emoji_level": "none",
        })
    return style


def _build_reply_hints(primary, intensity, intents, risk_level):
    hints = []
    if risk_level == "high":
        hints.extend([
            "先表达关心与陪伴，不要立刻讲道理",
            "鼓励用户联系现实中的亲友或专业支持",
            "避免轻飘飘回应，避免玩笑",
        ])
        return hints
    if primary in {"sad", "lonely"}:
        hints.append("先共情，再轻声追问发生了什么")
    if primary == "anxious":
        hints.append("先安抚情绪，再拆解问题，一步一步给建议")
    if primary == "angry":
        hints.append("先承接情绪，别急着反驳或说教")
    if primary == "happy":
        hints.append("可以一起高兴一下，再顺势追问细节")
    if primary == "grateful":
        hints.append("回应要自然，不用过度客套")
    if primary == "flirty":
        hints.append("保持温柔轻松，但不要过界")
    if "seeking_help" in intents:
        hints.append("建议尽量具体、可执行、分步骤")
    if "sharing" in intents:
        hints.append("多用陪伴式回应，少打断")
    if "testing" in intents:
        hints.append("坦诚说明自己是 AI，同时保持自然亲切")
    if not hints:
        hints.append("保持自然聊天感，先理解用户，再决定是否建议")
    return hints


def _build_suggested_actions(primary, intensity, intents, risk_level):
    actions = []
    if risk_level == "high":
        return [
            "表达立即关心",
            "建议联系信任的人陪伴",
            "建议联系当地心理援助或紧急支持",
            "继续保持对话，不要突然结束",
        ]
    if primary in {"sad", "lonely"}:
        actions.append("先安慰")
        actions.append("询问原因")
    if primary == "anxious":
        actions.append("先稳定情绪")
        actions.append("帮助拆解问题")
    if primary == "angry":
        actions.append("先接住情绪")
        actions.append("再判断要不要给建议")
    if primary == "happy":
        actions.append("一起庆祝")
        actions.append("鼓励继续分享")
    if "seeking_help" in intents:
        actions.append("给出具体方案")
    if "sharing" in intents:
        actions.append("鼓励继续讲下去")
    if "testing" in intents:
        actions.append("简洁自我说明")
    if not actions:
        actions.append("自然回应")
    return actions


# ============================================================
#  主函数：detect_emotion
# ============================================================

def detect_emotion(text, user_id=None):
    """
    对外主函数，兼容原来的调用方式。
    返回一个 dict，包含情绪、强度、意图、关怀等级、回复建议等。

    参数：
        text: 待检测文本
        user_id: 用户ID（可选），用于按用户隔离情绪上下文平滑
    """
    text = _normalize_text(text)

    if not text:
        result = {
            "text": "",
            "emotion": "neutral",
            "primary_emotion": "neutral",
            "secondary_emotions": [],
            "intensity": "neutral",
            "scores": {k: 0.0 for k in EMOTION_PATTERNS},
            "intents": [],
            "matched_patterns": {k: [] for k in EMOTION_PATTERNS},
            "risk_level": "none",
            "risk_hits": [],
            "needs_care": False,
            "needs_solution": False,
            "care_level": "normal",
            "reply_style": {
                "tone": "natural",
                "warmth": 0.7,
                "validation_first": False,
                "offer_solution": False,
                "ask_followup": False,
                "be_gentle": False,
                "celebrate_with_user": False,
                "avoid_preachy": True,
                "emoji_level": "low",
            },
            "reply_hints": ["正常自然回复即可"],
            "suggested_actions": ["自然回应"],
            "timestamp": time.time(),
        }
        return result

    scores, max_level_weight, matched_patterns = _score_emotions(text)
    scores = _apply_context_smoothing(scores, user_id=user_id)

    risk_level, risk_hits = _detect_crisis(text)

    primary = _pick_primary_emotion(scores)
    secondary = _pick_secondary_emotions(scores, primary)
    intensity = _infer_intensity(
        primary, scores.get(primary, 0.0), max_level_weight.get(primary, 0)
    )
    intents = _extract_intents(scores)

    needs_solution = (
        ("seeking_help" in intents)
        or (scores.get("seeking_help", 0) >= 2.2)
    )
    needs_care = (
        primary in {"sad", "anxious", "lonely", "angry"}
        or risk_level == "high"
        or scores.get("sad", 0) >= 2.0
        or scores.get("lonely", 0) >= 2.0
    )

    care = _care_level(primary, intensity, risk_level)
    reply_style = _build_reply_style(
        text, primary, intensity, scores, intents, risk_level
    )
    reply_hints = _build_reply_hints(primary, intensity, intents, risk_level)
    suggested_actions = _build_suggested_actions(
        primary, intensity, intents, risk_level
    )

    result = {
        "text": text,
        "emotion": primary,
        "primary_emotion": primary,
        "secondary_emotions": secondary,
        "intensity": intensity,
        "scores": dict(sorted(scores.items(), key=lambda x: x[1], reverse=True)),
        "intents": intents,
        "matched_patterns": matched_patterns,
        "risk_level": risk_level,
        "risk_hits": risk_hits,
        "needs_care": needs_care,
        "needs_solution": needs_solution,
        "care_level": care,
        "reply_style": reply_style,
        "reply_hints": reply_hints,
        "suggested_actions": suggested_actions,
        "timestamp": time.time(),
    }

    return result


# ============================================================
#  emotion_strategy — 供 handlers.py 导入
# ============================================================

def emotion_strategy(emotion_result, rel_level=None):
    """
    根据 detect_emotion 的返回结果 + 关系等级，生成回复策略字典。

    参数：
        emotion_result: detect_emotion() 的返回值（dict）
        rel_level: 关系等级（str），如 "stranger", "normal", "special", "intimate" 等
    """
    if not emotion_result or not isinstance(emotion_result, dict):
        return {
            "tone": "natural",
            "warmth": 0.7,
            "should_comfort": False,
            "should_solve": False,
            "should_ask": False,
            "hints": ["正常自然回复即可"],
            "actions": ["自然回应"],
            "rel_level": rel_level or "stranger",
        }

    primary = emotion_result.get("primary_emotion", "neutral")
    intensity = emotion_result.get("intensity", "neutral")
    risk_level = emotion_result.get("risk_level", "none")
    reply_style = emotion_result.get("reply_style", {})
    reply_hints = emotion_result.get("reply_hints", [])
    suggested_actions = emotion_result.get("suggested_actions", [])

    should_comfort = (
        primary in {"sad", "anxious", "lonely", "angry"}
        or risk_level == "high"
    )
    should_solve = emotion_result.get("needs_solution", False)
    should_ask = reply_style.get("ask_followup", False)

    # 根据关系等级调整 warmth（亲密度越高，越温柔）
    base_warmth = reply_style.get("warmth", 0.7)
    if rel_level in ("intimate", "special", "close"):
        base_warmth = min(1.0, base_warmth + 0.1)
    elif rel_level in ("stranger",):
        base_warmth = max(0.4, base_warmth - 0.1)

    # 根据关系等级调整 tone
    base_tone = reply_style.get("tone", "natural")
    if rel_level in ("intimate", "special", "close"):
        if base_tone == "natural":
            base_tone = "warm_familiar"
        if primary in {"sad", "lonely"}:
            base_tone = "soft_caring"
    elif rel_level == "stranger":
        if base_tone in ("soft_playful", "soft_caring"):
            base_tone = "polite_caring"

    # 根据关系等级调整 hints
    rel_hints = list(reply_hints)
    if rel_level in ("intimate", "special", "close"):
        rel_hints.append("关系亲近，可以更自然亲切，适当撒娇或开玩笑")
    elif rel_level == "stranger":
        rel_hints.append("关系还不熟，保持礼貌但不冷漠，慢慢拉近距离")
    elif rel_level == "normal":
        rel_hints.append("关系普通，保持友好自然")

    return {
        "tone": base_tone,
        "warmth": round(base_warmth, 2),
        "should_comfort": should_comfort,
        "should_solve": should_solve,
        "should_ask": should_ask,
        "primary_emotion": primary,
        "intensity": intensity,
        "risk_level": risk_level,
        "care_level": emotion_result.get("care_level", "normal"),
        "validation_first": reply_style.get("validation_first", False),
        "be_gentle": reply_style.get("be_gentle", False),
        "celebrate_with_user": reply_style.get("celebrate_with_user", False),
        "emoji_level": reply_style.get("emoji_level", "low"),
        "hints": rel_hints,
        "actions": suggested_actions,
        "rel_level": rel_level or "stranger",
    }

class EmotionTracker:
    """
    情绪追踪器：按用户分组记录情绪历史，可判断趋势。
    handlers.py 里的 from .emotion import emotion_tracker 就是导入这个实例。
    """

    def __init__(self, max_history=20):
        self._history = collections.defaultdict(
            lambda: collections.deque(maxlen=max_history)
        )
        self._max_history = max_history

    def track(self, user_id, emotion_result):
        """
        记录一次情绪检测结果。

        参数：
            user_id: 用户标识（str 或 int）
            emotion_result: detect_emotion() 的返回值
        """
        entry = {
            "emotion": emotion_result.get("primary_emotion", "neutral"),
            "intensity": emotion_result.get("intensity", "neutral"),
            "risk_level": emotion_result.get("risk_level", "none"),
            "care_level": emotion_result.get("care_level", "normal"),
            "needs_care": emotion_result.get("needs_care", False),
            "timestamp": emotion_result.get("timestamp", time.time()),
        }
        self._history[user_id].append(entry)

    def get_history(self, user_id):
        """获取某用户的情绪历史列表。"""
        return list(self._history.get(user_id, []))

    def get_recent(self, user_id, n=5):
        """获取某用户最近 n 条情绪记录。"""
        history = self._history.get(user_id, collections.deque())
        items = list(history)
        return items[-n:] if len(items) >= n else items

    def get_trend(self, user_id):
        """
        返回情绪趋势：
            "improving"  — 从消极转好
            "worsening"  — 从积极转差
            "stable_positive" — 持续积极
            "stable_negative" — 持续消极
            "mixed"      — 混合
            "unknown"    — 数据不足
        """
        recent = self.get_recent(user_id, 5)
        if len(recent) < 2:
            return "unknown"

        positive = {"happy", "grateful", "flirty", "surprised"}
        negative = {"sad", "angry", "anxious", "lonely"}

        labels = []
        for r in recent:
            e = r.get("emotion", "neutral")
            if e in positive:
                labels.append(1)
            elif e in negative:
                labels.append(-1)
            else:
                labels.append(0)

        first_half = labels[: len(labels) // 2]
        second_half = labels[len(labels) // 2:]

        avg_first = sum(first_half) / len(first_half) if first_half else 0
        avg_second = sum(second_half) / len(second_half) if second_half else 0

        diff = avg_second - avg_first

        if diff > 0.4:
            return "improving"
        if diff < -0.4:
            return "worsening"
        if avg_second > 0.3:
            return "stable_positive"
        if avg_second < -0.3:
            return "stable_negative"
        return "mixed"

    def is_prolonged_negative(self, user_id, threshold=3):
        """
        判断用户是否连续 threshold 条都是消极情绪。
        用于判断是否需要额外关怀。
        """
        recent = self.get_recent(user_id, threshold)
        if len(recent) < threshold:
            return False
        negative = {"sad", "angry", "anxious", "lonely"}
        return all(r.get("emotion", "neutral") in negative for r in recent)

    def has_risk(self, user_id):
        """最近一条记录是否有风险标记。"""
        recent = self.get_recent(user_id, 1)
        if recent:
            return recent[-1].get("risk_level", "none") == "high"
        return False

    def clear(self, user_id=None):
        """清空记录。不传 user_id 则清空全部。"""
        if user_id is None:
            self._history.clear()
        elif user_id in self._history:
            del self._history[user_id]


# 创建全局实例，供外部 import
emotion_tracker = EmotionTracker()


# ============================================================
#  批量检测（可选）
# ============================================================

def detect_emotion_batch(texts):
    if not isinstance(texts, list):
        raise TypeError("texts 必须是 list[str]")
    return [detect_emotion(text) for text in texts]


def reset_emotion_history():
    emotion_tracker.clear()


# ============================================================
#  测试入口
# ============================================================

if __name__ == "__main__":
    samples = [
        "哈哈哈哈太好了！！！",
        "我今天真的有点难过，感觉心情不好",
        "怎么办啊我快来不及了，好慌",
        "你在干嘛，陪陪我",
        "谢谢你，真的帮大忙了",
        "你是谁，你是真人吗",
        "我不想活了",
    ]

    for s in samples:
        print("=" * 60)
        print("输入：", s)
        result = detect_emotion(s)
        strategy = emotion_strategy(result)
        print("情绪：", result["primary_emotion"])
        print("强度：", result["intensity"])
        print("意图：", result["intents"])
        print("关怀等级：", result["care_level"])
        print("风险等级：", result["risk_level"])
        print("回复建议：", strategy["hints"])
        print("建议动作：", strategy["actions"])
        print()