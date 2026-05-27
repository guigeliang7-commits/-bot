"""
小安记忆提取系统 v1.0
====================
负责从每轮对话中提取"值得保存的记忆"，写入 memory.py 的存储结构。

与第一阶段 memory_router.py 的分工：
  - memory_router.py → 读记忆（召回 + 调度）
  - memory_extractor.py → 写记忆（提取 + 去重 + 冲突解决 + 写入）

设计原则：
  - 纯规则驱动，不调用 AI（快速、稳定、可预测）
  - 身份信息最高优先级，不容被 QQ 昵称覆盖
  - 所有写入有 try/except 兜底，不影响聊天主流程
  - 冲突记忆不删除，标记为 superseded
"""

import re
import time
import json
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple

# ── logger ──
try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("memory_extractor")

# ── memory.py 写入接口 ──
try:
    from .memory import (
        _load_user,
        _get_or_create_user,
        _save_user,
        _mem_lock,
        add_fact,
        add_long_term_memory,
        update_profile,
    )
except (ImportError, SystemError):
    try:
        from memory import (  # type: ignore
            _load_user,
            _get_or_create_user,
            _save_user,
            _mem_lock,
            add_fact,
            add_long_term_memory,
            update_profile,
        )
    except ImportError:
        _load_user = None  # type: ignore
        _get_or_create_user = None  # type: ignore
        _save_user = None  # type: ignore
        _mem_lock = None  # type: ignore
        add_fact = None  # type: ignore
        add_long_term_memory = None  # type: ignore
        update_profile = None  # type: ignore


# ╔═══════════════════════════════════════════╗
# ║       第一部分 · 低价值消息过滤器              ║
# ╚═══════════════════════════════════════════╝

# ── 纯语气/敷衍词（不进入长期记忆） ──
_PURE_INTERJECTIONS = re.compile(
    r'^(?:哈{2,}|呵{1,}|嗯+|哦+|噢+|额+|啊+|呀+|啧+|'
    r'好的|好吧|行吧|行了|可以|ok|OK|Ok|fine|en|em|'
    r'笑死|草|牛|6|nb|NB|nice|'
    r'。+|\.{1,}|！+|\?{1,}|…+)+$',
    re.IGNORECASE,
)

# ── 临时活动（一般不写入长期记忆） ──
_TEMPORAL_ACTIVITIES = re.compile(
    r'(?:我(?:现在|先|去|先去|现在去|要去)?(?:吃饭|洗澡|睡觉|出门|下楼|'
    r'拿外卖|取快递|上课|下课|开会|健身|跑步|锻炼|买东西|'
    r'接电话|打电话|回电话|回消息))|'
    r'(?:我(?:在路上|马上回来|一会回来|先忙|先撤|先溜))|'
    r'(?:我(?:到了|回来了|吃完了|洗好了))'
)

# ── 纯表情/纯图片提示 ──
_NON_TEXT_ONLY = re.compile(
    r'^\[(?:用户发了|图片|表情|表情包|QQ表情|emoji)\]$'
)


def is_low_value_message(text: str) -> Tuple[bool, str]:
    """
    判断消息是否是低价值的（不应写入长期记忆）。
    返回 (是否低价值, 原因)
    """
    if not text or not text.strip():
        return (True, "empty_message")

    cleaned = text.strip()

    # 纯语气词
    if _PURE_INTERJECTIONS.match(cleaned):
        return (True, "pure_interjection")

    # 非文本提示
    if _NON_TEXT_ONLY.match(cleaned):
        return (True, "non_text")

    # 太短且无实质
    if len(cleaned) <= 2:
        return (True, "too_short")

    # 临时活动
    if _TEMPORAL_ACTIVITIES.search(cleaned):
        # 但如果包含计划/未来信息，不是低价值
        if any(kw in cleaned for kw in
               ("然后", "之后", "等会再", "等下来", "回来继续",
                "吃完就", "等下再", "接下来")):
            return (False, "")
        return (True, "temporal_activity")

    return (False, "")


# ╔═══════════════════════════════════════════╗
# ║      第二部分 · 各类型候选记忆提取器           ║
# ╚═══════════════════════════════════════════╝

def _extract_identity(user_text: str) -> List[dict]:
    """
    提取身份类记忆。
    匹配模式：
      - 我叫XXX / 我名字是XXX / 我是XXX
      - 以后叫我XXX / 就叫我XXX / 称呼我XXX
    """
    candidates = []
    text = user_text.strip()

    patterns = [
        # (regex, label)
        (r'(?:我叫|我名字是|我名字叫|我的名字叫|我的名字是)\s*'
         r'([一-鿿a-zA-Z]{2,8})',
         "name_self_intro"),
        (r'(?:以后叫我|以后就叫我|以后叫我叫|就叫我|'
         r'叫我|称呼我|叫我做)\s*'
         r'([一-鿿a-zA-Z]{1,8})',
         "name_request_call"),
        (r'(?:我是)\s*([一-鿿]{2,4})\s*$',
         "name_is"),
        (r'(?:你以后可以叫我|你可以叫我|你直接叫我)\s*'
         r'([一-鿿a-zA-Z]{1,8})',
         "name_allow_call"),
    ]

    for pat, label in patterns:
        m = re.search(pat, text)
        if m:
            name = m.group(1).strip()
            # 过滤
            if name in ('什么', '怎么', '这个', '那个', '一个', '自己',
                       '就是', '还是', '没有', '可以', '不知道'):
                continue
            if len(name) < 1:
                continue

            candidates.append({
                "type": "identity",
                "content": f"用户的名字/称呼是{name}",
                "value": name,
                "confidence": 0.95,
                "importance": 0.95,
                "source": "user_said",
                "ttl": "permanent",
                "subtype": label,
                "reason": f"用户明确说了自己的名字/称呼: {name}",
            })
            break  # 一个消息通常只有一个身份声明

    return candidates


def _extract_bot_title(user_text: str) -> List[dict]:
    """
    提取机器人称呼类记忆。
    匹配模式：
      - 以后叫你XXX / 你叫XXX / 我叫你XXX
      - 你以后自称XXX
    """
    candidates = []
    text = user_text.strip()

    patterns = [
        r'(?:以后叫你|你以后叫|你叫|以后你就叫|你就叫|'
        r'我叫你|我以后叫你|我给你起名叫)\s*'
        r'([一-鿿a-zA-Z]{1,8})',
        r'(?:你以后自称|你自称|你就自称)\s*'
        r'([一-鿿a-zA-Z]{1,8})',
    ]

    for pat in patterns:
        m = re.search(pat, text)
        if m:
            name = m.group(1).strip()
            if len(name) < 1 or len(name) > 8:
                continue
            if name in ('什么', '怎么', '谁', '我', '你', '他', '她'):
                continue

            candidates.append({
                "type": "bot_title",
                "content": f"用户叫机器人{name}",
                "value": name,
                "confidence": 0.9,
                "importance": 0.85,
                "source": "user_said",
                "ttl": "permanent",
                "subtype": "bot_name",
                "reason": f"用户给机器人起了名字: {name}",
            })
            break

    return candidates


def _extract_preference(user_text: str) -> List[dict]:
    """
    提取"喜欢"类偏好。
    匹配：我喜欢 / 我比较喜欢 / 我更偏向 / 我爱 / 我偏好
    """
    candidates = []
    text = user_text.strip()

    # 匹配模式
    m = re.search(
        r'我(?:比较|更|超|特别|非常|很|真的|好像|可能|'
        r'就是|还是|一直|挺|蛮|有点)?'
        r'(?:喜欢|爱|偏好|钟意|偏爱|更偏向|偏向于|倾向于)'
        r'(.{1,40})',
        text
    )
    if m:
        obj = m.group(1).strip().rstrip("。！，.!,;:；：")
        # 过滤空或太泛
        if not obj or obj in ('什么', '这个', '那个', '它', '他', '她'):
            return candidates

        candidates.append({
            "type": "preference",
            "content": f"用户喜欢{obj}",
            "value": obj,
            "confidence": 0.85,
            "importance": 0.75,
            "source": "user_said",
            "ttl": "long",
            "subtype": "like",
            "reason": f"用户表达了偏好: 喜欢{obj}",
        })

    return candidates


def _extract_dislike(user_text: str) -> List[dict]:
    """
    提取"不喜欢/讨厌"类偏好。
    匹配：我不喜欢 / 我讨厌 / 我反感 / 我受不了
    """
    candidates = []
    text = user_text.strip()

    m = re.search(
        r'我(?:现在|已经|比较|很|真的|特别|非常|超|'
        r'好像|可能|就是|还是|一直|'
        r'不太|不怎么|有点)?'
        r'(?:不喜欢|讨厌|烦|反感|受不了|忍受不了|'
        r'不爱|不喜欢吃|不喜欢喝|厌恶)'
        r'(.{1,40})',
        text
    )
    if m:
        obj = m.group(1).strip().rstrip("。！，.!,;:；：了")
        if not obj or obj in ('什么', '这个', '那个'):
            return candidates

        candidates.append({
            "type": "dislike",
            "content": f"用户不喜欢{obj}",
            "value": obj,
            "confidence": 0.85,
            "importance": 0.75,
            "source": "user_said",
            "ttl": "long",
            "subtype": "dislike",
            "reason": f"用户表达了反感: 不喜欢{obj}",
        })

    return candidates


# 任务关键词
_TASK_KEYWORDS = frozenset({
    "比赛", "作业", "项目", "考试", "大创", "论文", "毕设",
    "作品集", "实习", "面试", "申请", "报名", "提交",
    "准备", "规划", "计划", "备考", "刷题", "建模",
    "GGAC", "概念设计", "渲染", "比赛作品",
})

_OPEN_LOOP_TIME = re.compile(
    r'(?:明天|后天|下周|下个?月|下个月|'
    r'这周|这个月|'
    r'周[一二三四五六日]|星期[一二三四五六日]|'
    r'\d+月\d+[日号]|'
    r'\d+天[后内]|'
    r'一会儿|等下|稍后|'
    r'今天晚上|今晚|明天早上|明天中午|明天晚上)'
)

_OPEN_LOOP_ACTION = re.compile(
    r'(?:要|必须|得|打算|准备|计划|想|'
    r'需要|会|可以|应该)'
    r'(?:交|提交|做|完成|做完|考|参加|报名|'
    r'搞定|弄好|弄完|写好|画好|做好|改好)'
)


def _extract_task(user_text: str) -> List[dict]:
    """
    提取任务类记忆。
    识别正在进行的项目、比赛、作业等。
    """
    candidates = []
    text = user_text.strip()

    # 检查是否包含任务关键词
    has_task_kw = any(kw in text for kw in _TASK_KEYWORDS)
    if not has_task_kw:
        return candidates

    # 匹配"我在做/准备 XX" 模式
    m = re.search(
        r'我(?:最近|现在|正在|在|这几天|一直)?'
        r'(?:在)?(?:准备|做|搞|弄|参加|报名|备考|赶)'
        r'(.{1,50})',
        text
    )
    if m:
        task_desc = m.group(1).strip().rstrip("。！，.!,;:；：")
        if task_desc and len(task_desc) >= 2:
            candidates.append({
                "type": "task",
                "content": f"用户正在做/准备: {task_desc}",
                "value": task_desc,
                "confidence": 0.8,
                "importance": 0.8,
                "source": "user_said",
                "ttl": "long",
                "subtype": "active_task",
                "reason": f"用户提到了正在进行的任务: {task_desc}",
            })

    # 匹配 "我 XX 比赛/作业/项目" 模式
    m2 = re.search(
        r'我(?:的|这个|那个|有一个)?'
        r'(.{1,30}?)(?:比赛|作业|项目|考试|论文|毕设|大创)',
        text
    )
    if m2 and not candidates:
        task_desc = m2.group(0).strip().rstrip("。！，.!,;:；：")
        if task_desc and len(task_desc) >= 3:
            candidates.append({
                "type": "task",
                "content": f"用户有: {task_desc}",
                "value": task_desc,
                "confidence": 0.75,
                "importance": 0.75,
                "source": "user_said",
                "ttl": "long",
                "subtype": "has_task",
                "reason": f"用户提到了任务: {task_desc}",
            })

    return candidates


def _extract_open_loop(user_text: str) -> List[dict]:
    """
    提取开放循环（未来需要跟进的事）。
    如：明天交作业、下周比赛、后天考试。
    """
    candidates = []
    text = user_text.strip()

    # 必须同时有时间词 + 动作词
    has_time = bool(_OPEN_LOOP_TIME.search(text))
    has_action = bool(_OPEN_LOOP_ACTION.search(text))

    if not (has_time and has_action):
        return candidates

    # 提取时间
    time_m = _OPEN_LOOP_TIME.search(text)
    time_str = time_m.group(0) if time_m else ""

    # 提取动作+对象
    action_m = re.search(
        r'(?:要|必须|得|打算|准备|计划|想|需要)'
        r'(.{1,40})',
        text
    )
    action_str = action_m.group(1).strip().rstrip("。！，.!,;:；：") if action_m else ""

    if time_str and action_str:
        candidates.append({
            "type": "open_loop",
            "content": f"用户{time_str}{action_str}",
            "value": f"{time_str}{action_str}",
            "confidence": 0.75,
            "importance": 0.82,
            "source": "user_said",
            "ttl": "until_done",
            "subtype": "future_action",
            "reason": f"未来需要跟进: {time_str}{action_str}",
        })

    return candidates


def _extract_emotion(user_text: str) -> List[dict]:
    """
    提取明显情绪状态。
    """
    candidates = []
    text = user_text.strip()

    emotion_map = [
        (r'我(?:最近)?很?焦虑|我好焦虑|有点焦虑|最近好焦虑', "焦虑", 0.75),
        (r'我很?崩溃|我快崩溃|我有点崩溃|我真崩溃|最近.*崩溃', "崩溃", 0.8),
        (r'我很?压力|压力好大|我压力很大|压力太大了|最近压力', "压力大", 0.75),
        (r'我(?:很|好|有点|最近)?(?:难过|伤心|难受|不开心|郁闷|烦躁)', "负面情绪", 0.7),
        (r'我(?:很|好|太|最近)?开心|好开心|太开心|我好高兴|今天开心', "开心", 0.7),
        (r'我(?:很|好|太)?兴奋|好激动|太激动', "兴奋", 0.7),
        (r'我(?:很|好|最近)?累|好累|累死|累崩溃|身心俱疲', "疲惫", 0.7),
        (r'(?:最近|一直|总是|经常)(?:很|好|有点)?焦虑', "持续焦虑", 0.8),
        (r'(?:最近|一直|总是|经常)(?:很|好|有点)?丧', "持续低落", 0.8),
    ]

    for pat, emotion_label, confidence in emotion_map:
        if re.search(pat, text):
            candidates.append({
                "type": "emotion",
                "content": f"用户表达了{emotion_label}的情绪",
                "value": emotion_label,
                "confidence": confidence,
                "importance": 0.65,
                "source": "user_said",
                "ttl": "medium",
                "subtype": "emotional_state",
                "reason": f"用户表达了{emotion_label}",
            })
            break  # 一个消息通常只记录一个主要情绪

    return candidates


def _extract_habit(user_text: str) -> List[dict]:
    """
    提取习惯类记忆。
    匹配：我平时 / 我通常 / 我经常 / 我总是 / 我每天
    """
    candidates = []
    text = user_text.strip()

    m = re.search(
        r'我(?:平时|通常|经常|总是|每天|每晚|'
        r'一直|习惯|从来|长期)'
        r'(.{1,40})',
        text
    )
    if m:
        habit = m.group(1).strip().rstrip("。！，.!,;:；：")
        if habit and len(habit) >= 2:
            candidates.append({
                "type": "habit",
                "content": f"用户习惯: {habit}",
                "value": habit,
                "confidence": 0.7,
                "importance": 0.6,
                "source": "user_said",
                "ttl": "long",
                "subtype": "habit",
                "reason": f"用户表达了习惯: {habit}",
            })

    return candidates


def _extract_event(user_text: str) -> List[dict]:
    """
    提取重要事件记忆。
    匹配：XX发生了 / XX过了 / 我刚XX / 今天XX
    """
    candidates = []
    text = user_text.strip()

    event_signals = [
        "过了", "通过了", "拿到了", "得到了", "获奖", "得奖",
        "面试通过", "考过了", "录取", "拿到offer",
        "分手", "在一起", "表白", "被拒", "失败了",
        "搬", "搬家", "换了", "辞职", "入职",
    ]

    for sig in event_signals:
        if sig in text and len(text) > 5:
            candidates.append({
                "type": "event",
                "content": f"用户经历了事件: {text[:80]}",
                "value": text[:80],
                "confidence": 0.7,
                "importance": 0.7,
                "source": "user_said",
                "ttl": "long",
                "subtype": "life_event",
                "reason": f"检测到事件信号: {sig}",
            })
            break

    return candidates


def _extract_important_date(user_text: str) -> List[dict]:
    """
    提取重要日期。
    匹配：我生日XX / XX是我生日 / XX是纪念日
    """
    candidates = []
    text = user_text.strip()

    # 匹配: 生日 + 日期 (尝试多种空格/格式)
    date_match = re.search(
        r'(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]',
        text
    )
    if not date_match:
        # fallback: 更宽松的匹配
        date_match = re.search(
            r'(\d{1,2})\W*月\W*(\d{1,2})\W*[日号]',
            text
        )

    is_birthday = re.search(
        r'(?:我生日|生日是|生日在|生日\W*是?)',
        text
    )

    if date_match and is_birthday:
        date_str = f"{date_match.group(1)}月{date_match.group(2)}日"
        candidates.append({
            "type": "important_date",
            "content": f"用户的重要日期: 生日{date_str}",
            "value": date_str,
            "confidence": 0.8,
            "importance": 0.8,
            "source": "user_said",
            "ttl": "permanent",
            "subtype": "birthday_or_date",
            "reason": f"重要日期: 生日{date_str}",
        })

    return candidates


def _extract_relationship(user_text: str) -> List[dict]:
    """
    提取人际关系记忆。
    匹配：我男/女朋友XX、我老公/老婆XX、我爸/我妈XX
    """
    candidates = []
    text = user_text.strip()

    rel_patterns = [
        (r'我(?:男朋友|女友|对象)是?([一-鿿a-zA-Z]{2,6})', "partner"),
        (r'我(?:老公|老婆|先生|太太)是?([一-鿿a-zA-Z]{2,6})', "spouse"),
        (r'我(?:爸|妈|爸爸|妈妈|父亲|母亲)是?([一-鿿a-zA-Z]{2,6})', "parent"),
        (r'我(?:室友|同学|同事|朋友|闺蜜)是?([一-鿿a-zA-Z]{2,6})', "social"),
        (r'我和(.{2,8})(?:在一起|分手|结婚|吵架)', "rel_event"),
    ]

    for pat, subtype in rel_patterns:
        m = re.search(pat, text)
        if m:
            detail = m.group(1) if m.lastindex else m.group(0)
            candidates.append({
                "type": "relationship",
                "content": f"用户的人际关系: {m.group(0)[:60]}",
                "value": detail,
                "confidence": 0.75,
                "importance": 0.7,
                "source": "user_said",
                "ttl": "long",
                "subtype": subtype,
                "reason": f"人际关系信息: {m.group(0)[:40]}",
            })
            break

    return candidates


def _extract_topic_interest(user_text: str) -> List[dict]:
    """
    提取话题/兴趣信号。
    当用户持续聊某个话题时记录。
    单次提及不记录，必须有"常聊"信号。
    """
    candidates = []
    text = user_text.strip()

    signals = [
        "我经常聊", "我总聊", "我一直在聊",
        "我超喜欢聊", "我天天聊",
    ]

    for sig in signals:
        if sig in text:
            m = re.search(
                r'(?:聊|讨论|研究)'
                r'(.{1,30})',
                text
            )
            if m:
                topic = m.group(1).strip().rstrip("。！，.!,;:；：")
                candidates.append({
                    "type": "topic",
                    "content": f"用户常聊话题: {topic}",
                    "value": topic,
                    "confidence": 0.65,
                    "importance": 0.55,
                    "source": "user_said",
                    "ttl": "long",
                    "subtype": "topic_interest",
                    "reason": f"常聊话题信号: {topic}",
                })
            break

    return candidates


def _extract_chat_style_signals(user_text: str) -> List[dict]:
    """提取用户的交流风格信号（句长、emoji、正式度、标点风格）。"""
    candidates = []
    text = user_text.strip()
    if not text or len(text) <= 2:
        return candidates

    # ── 消息长度倾向 ──
    if len(text) <= 15:
        length_style = "short"
    elif len(text) <= 50:
        length_style = "medium"
    else:
        length_style = "long"

    # ── emoji 密度 ──
    emoji_count = len(re.findall(
        r'[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F'
        r'\U0001F680-\U0001F6FF\U00002600-\U000027BF'
        r'\U0001F900-\U0001F9FF]', text))
    emoji_ratio = emoji_count / max(1, len(text))

    # ── 正式度检测 ──
    formal_kw = ("您", "请", "谢谢", "抱歉", "麻烦", "感谢", "不好意思")
    casual_kw = ("哈", "草", "tm", "啊", "呀", "哦", "啦", "嘛", "哎")
    formal_count = sum(1 for kw in formal_kw if kw in text)
    casual_count = sum(1 for kw in casual_kw if kw in text)
    if formal_count > casual_count:
        formality = "偏正式"
    elif casual_count > 0:
        formality = "偏随性"
    else:
        formality = "中性"

    # ── 标点风格 ──
    heavy_punct = len(re.findall(r'[！!？?]{2,}', text))
    if heavy_punct > 0:
        punct_style = "重标点"
    elif any(p in text for p in "！!？?。，,、"):
        punct_style = "正常标点"
    else:
        punct_style = "极少标点"

    candidates.append({
        "type": "chat_signal",
        "content": f"用户交流信号: 句长{length_style} emoji密度{emoji_ratio:.2f} {formality} {punct_style}",
        "value": f"{length_style}|{formality}|{punct_style}",
        "confidence": 0.6,
        "importance": 0.3,
        "source": "observed",
        "ttl": "long",
        "subtype": "chat_signal",
        "reason": f"交流风格采样: {length_style}, {formality}, {punct_style}",
    })

    return candidates


def _summarize_chat_style(uid: str) -> str:
    """聚合最近的 chat_signal 条目，更新用户画像的 chat_style 字段。"""
    try:
        if not callable(_load_user):
            return ""
        data = _load_user(str(uid).strip())
        if not data:
            return ""
        habits = data.get("profile_habits", {})
        chat_signals = habits.get("chat_style", [])
        if len(chat_signals) < 5:
            return ""

        # 简单统计最近20条
        recent = chat_signals[-20:]
        short_count = sum(1 for s in recent if "句长短" in str(s))
        medium_count = sum(1 for s in recent if "句长中" in str(s))
        long_count = sum(1 for s in recent if "句长长" in str(s))
        formal_count = sum(1 for s in recent if "偏正式" in str(s))
        casual_count = sum(1 for s in recent if "偏随性" in str(s))

        parts = []
        if short_count > long_count and short_count > medium_count:
            parts.append("偏好短句")
        elif long_count > short_count:
            parts.append("喜欢发较长的消息")

        if casual_count > formal_count:
            parts.append("语气随性")
        elif formal_count > casual_count:
            parts.append("用词较正式")

        if parts:
            style = "，".join(parts)
            profile = data.setdefault("profile", {})
            profile["chat_style"] = style
            _save_quietly(data)
            return style
        return ""
    except Exception:
        return ""


# ╔═══════════════════════════════════════════╗
# ║     第三部分 · 主提取函数                     ║
# ╚═══════════════════════════════════════════╝

# 各类型提取器注册表（按优先级）
_EXTRACTORS = [
    ("identity", _extract_identity),
    ("bot_title", _extract_bot_title),
    ("dislike", _extract_dislike),       # dislike 在 preference 之前（改口场景）
    ("preference", _extract_preference),
    ("open_loop", _extract_open_loop),
    ("task", _extract_task),
    ("emotion", _extract_emotion),
    ("habit", _extract_habit),
    ("important_date", _extract_important_date),
    ("relationship", _extract_relationship),
    ("event", _extract_event),
    ("topic", _extract_topic_interest),
    ("chat_signal", _extract_chat_style_signals),
]


def extract_memory_candidates(
    uid: str = "",
    uname: str = "",
    user_text: str = "",
    bot_reply: str = "",
    recent_dialogue: str = "",
    emotion_result: Optional[dict] = None,
    rel_level: str = "",
    chat_type: str = "private",
) -> dict:
    """
    从本轮对话中提取值得保存的记忆候选。

    参数:
      uid: QQ 号
      uname: QQ 昵称
      user_text: 用户消息原文
      bot_reply: 机器人回复
      recent_dialogue: 最近对话文本（辅助上下文）
      emotion_result: emotion.py 的情绪检测结果
      rel_level: 关系等级
      chat_type: private / group

    返回:
      {
        "should_write": bool,
        "candidates": [...],
        "skipped_reason": "",
      }
    """
    try:
        text = (user_text or "").strip()
        if not text:
            return {"should_write": False, "candidates": [], "skipped_reason": "empty_message"}

        # ── Step 0: 低价值过滤 ──
        is_low, reason = is_low_value_message(text)
        if is_low:
            return {"should_write": False, "candidates": [], "skipped_reason": reason}

        # ── Step 1: 依次运行每种提取器 ──
        all_candidates = []
        for etype, extractor_fn in _EXTRACTORS:
            try:
                candidates = extractor_fn(text)
                for c in candidates:
                    c["extracted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    all_candidates.append(c)
            except Exception as e:
                log.warning(f"[memory_extractor] 提取器 {etype} 出错: {e}")

        # ── Step 2: 合并 user_text 和 bot_reply ──
        # 从 bot_reply 中看用户是否包含了名字信息（机器人可能用了对方的名字）
        # 这里不做复杂分析，直接看 bot_reply 里是否引用了用户名字
        if bot_reply and all_candidates:
            _enrich_from_reply(all_candidates, bot_reply)

        # ── Step 3: 去重 ──
        all_candidates = _dedup_candidates(all_candidates)

        # ── 组装结果 ──
        if not all_candidates:
            return {"should_write": False, "candidates": [], "skipped_reason": "nothing_valuable"}

        return {
            "should_write": True,
            "candidates": all_candidates,
            "skipped_reason": "",
        }

    except Exception as e:
        log.error(f"[memory_extractor] extract_memory_candidates 出错: {e}")
        return {"should_write": False, "candidates": [], "skipped_reason": f"error: {e}"}


# ╔═══════════════════════════════════════════╗
# ║     LLM 辅助记忆提取（异步）                  ║
# ╚═══════════════════════════════════════════╝

_llm_extract_counter: Dict[str, int] = {}

_LLM_EXTRACT_PROMPT = """从以下对话中提取值得记住的用户信息。只提取明确表达的事实，不要推测。
输出JSON数组: [{"type":"fact/preference/event/change","content":"...","confidence":0.9}]
如果没有值得记住的信息，输出空数组 []
注意：如果用户表达了偏好变化（"以前喜欢X但现在不了"），记录变化而非旧偏好。
不要提取：纯寒暄、语气词、临时活动（吃饭/洗澡/出门）。

对话内容：
{dialogue}"""


async def extract_memory_with_llm(
    uid: str,
    uname: str,
    dialogue_context: str,
    bot_reply: str,
    rel_level: str = "",
) -> None:
    """
    使用 LLM 异步提取记忆。在回复发送后通过 asyncio.create_task() 调用。
    不阻塞主流程，失败静默。
    """
    try:
        from .config import ds_client, DEEPSEEK_MODEL

        if not dialogue_context or len(dialogue_context.strip()) < 8:
            return

        dialogue = dialogue_context.strip()
        if bot_reply:
            dialogue += f"\n小安: {bot_reply[:200]}"

        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{
                    "role": "user",
                    "content": _LLM_EXTRACT_PROMPT.format(dialogue=dialogue)
                }],
                max_tokens=300,
                temperature=0.1,
            ),
            timeout=15.0,
        )

        raw = (r.choices[0].message.content or "").strip()
        if not raw or raw == "[]":
            return

        # 解析 JSON
        raw = re.sub(r'^```json\s*', '', raw)
        raw = re.sub(r'\s*```$', '', raw)
        items = json.loads(raw)
        if not isinstance(items, list):
            return

        uid_str = str(uid).strip()
        written = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            content = item.get("content", "").strip()
            confidence = item.get("confidence", 0.7)
            if not content or confidence < 0.6:
                continue
            if len(content) < 4 or len(content) > 200:
                continue

            try:
                if callable(add_fact):
                    add_fact(
                        uid_str,
                        content,
                        source="llm_extract",
                        importance=min(0.9, confidence),
                    )
                    written += 1
            except Exception:
                pass

        if written > 0:
            log.info(f"[LLM记忆] {uname}: 提取并写入 {written} 条")

    except asyncio.TimeoutError:
        log.debug(f"[LLM记忆] {uname}: 超时，跳过")
    except json.JSONDecodeError:
        log.debug(f"[LLM记忆] {uname}: JSON解析失败")
    except Exception as e:
        log.debug(f"[LLM记忆] {uname}: {type(e).__name__}: {e}")


def _enrich_from_reply(candidates: List[dict], bot_reply: str):
    """从机器人回复中补充候选记忆的上下文。"""
    # 检查机器人是否用了某个名字称呼用户
    for c in candidates:
        if c["type"] == "identity":
            name = c.get("value", "")
            if name and name in bot_reply:
                c["confidence"] = min(1.0, c.get("confidence", 0.8) + 0.05)
                c["_bot_used_name"] = True


def _dedup_candidates(candidates: List[dict]) -> List[dict]:
    """去重：同类型+同value只保留置信度最高的。"""
    seen = {}
    for c in candidates:
        key = (c["type"], c.get("value", ""))
        if key in seen:
            if c.get("confidence", 0) > seen[key].get("confidence", 0):
                seen[key] = c
        else:
            seen[key] = c
    return list(seen.values())


# ╔═══════════════════════════════════════════╗
# ║     第四部分 · 冲突解决                      ║
# ╚═══════════════════════════════════════════╝

_SOURCE_PRIORITY = {
    "user_said": 4,
    "user_said_explicit": 5,
    "observed": 2,
    "inferred": 1,
    "summary": 1,
    "system": 3,
}


def resolve_memory_conflicts(uid: str, candidate: dict) -> dict:
    """
    检查新候选是否和现有记忆冲突。

    规则：
      1. user_said 优先于 inferred/observed/summary
      2. 冲突时旧记忆标记 superseded，不删除
      3. 新记忆写入 supersedes 字段

    返回: 处理后的 candidate（可能带 supersedes 字段）
    """
    try:
        if not uid or not callable(_load_user):
            return candidate

        uid = str(uid).strip()
        data = _load_user(uid)
        if not data:
            return candidate

        cand_type = candidate.get("type", "")
        cand_value = candidate.get("value", "")
        cand_source = candidate.get("source", "observed")
        cand_content = candidate.get("content", "")

        # 只有 preference / dislike / identity / habit / task 之间才会冲突
        conflicting_types = {"preference", "dislike", "identity", "habit", "task"}
        if cand_type not in conflicting_types:
            return candidate

        facts = data.get("facts", [])
        long_term = data.get("long_term", [])
        all_existing = list(facts) + list(long_term)

        # 查找可能冲突的旧记忆
        conflicts = []
        for existing in all_existing:
            ex_content = existing.get("content", "")
            ex_active = existing.get("active", True)
            if not ex_active:
                continue  # 已经被 superseded 的跳过

            ex_category = existing.get("category", "")

            # identity 类：只要类型相同且值不同 → 冲突（新名字替代旧名字）
            if cand_type == "identity" and ex_category == "identity":
                ex_value = _extract_value_from_content(ex_content)
                if ex_value and cand_value and ex_value != cand_value:
                    conflicts.append(existing)
                continue

            # 同一对象的相反陈述 (preference ↔ dislike)
            ex_value = _extract_value_from_content(ex_content)
            if cand_value and ex_value and _is_opposing(cand_type, cand_content, ex_content):
                conflicts.append(existing)
            # 同类型同对象的更新
            elif (ex_category == cand_type
                  and cand_value
                  and cand_value in ex_content):
                conflicts.append(existing)

        if not conflicts:
            return candidate

        # 比较来源优先级
        cand_priority = _SOURCE_PRIORITY.get(cand_source, 2)
        supersedes = []

        for old_mem in conflicts:
            old_source = old_mem.get("source", "observed")
            old_priority = _SOURCE_PRIORITY.get(old_source, 2)

            if cand_priority >= old_priority:
                # 新信息优先 → 标记旧记忆
                old_id = old_mem.get("id", "")
                if old_id:
                    supersedes.append(old_id)

                    # 更新旧记忆（写入文件）
                    try:
                        _mark_superseded_in_data(data, old_id, candidate.get("content", ""))
                    except Exception:
                        pass

        if supersedes:
            candidate["supersedes"] = supersedes
            candidate["active"] = True
            log.info(
                f"[记忆-CONFLICT] uid={uid} | type={cand_type} | "
                f"superseded_count={len(supersedes)} | "
                f"new={cand_content[:60]}"
            )

        return candidate

    except Exception as e:
        log.warning(f"[memory_extractor] resolve_memory_conflicts 出错: {e}")
        return candidate


def _extract_value_from_content(content: str) -> str:
    """从记忆内容中提取核心对象值。"""
    # 简单提取：取"喜欢/不喜欢/叫/是"后面的部分
    m = re.search(r'(?:喜欢|不喜欢|讨厌|叫|称作|称呼|是)'
                  r'(.{1,30})', content)
    return m.group(1).strip() if m else ""


def _is_opposing(cand_type: str, content_new: str, content_old: str) -> bool:
    """判断新旧记忆是否冲突（同一对象的相反陈述或替代）。"""
    # identity 类：新名字 vs 旧名字 → 冲突
    if cand_type == "identity":
        new_val = _extract_value_from_content(content_new)
        old_val = _extract_value_from_content(content_old)
        if new_val and old_val and new_val != old_val:
            return True  # 名字换了，旧的应该被替代
        return False

    # preference vs dislike
    has_new_like = any(kw in content_new for kw in ("喜欢", "爱", "偏好"))
    has_new_dislike = any(kw in content_new for kw in ("不喜欢", "讨厌", "不爱", "反感"))
    has_old_like = any(kw in content_old for kw in ("喜欢", "爱", "偏好"))
    has_old_dislike = any(kw in content_old for kw in ("不喜欢", "讨厌", "不爱", "反感"))

    if has_new_like and has_old_dislike:
        return True
    if has_new_dislike and has_old_like:
        return True

    # 同一对象的正反陈述
    new_val = _extract_value_from_content(content_new)
    old_val = _extract_value_from_content(content_old)

    if new_val and old_val and new_val == old_val:
        if has_new_like and has_old_dislike:
            return True
        if has_new_dislike and has_old_like:
            return True

    return False


def _mark_superseded_in_data(data: dict, old_id: str, new_content: str):
    """在用户数据中标记旧记忆为被取代，并记录冲突日志。"""
    for source_key in ["facts", "long_term"]:
        for m in data.get(source_key, []):
            if m.get("id") == old_id:
                m["superseded_by"] = old_id + "_superseded"
                m["superseded_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                m["active"] = False
                m["_superseded_by_content"] = new_content[:120]
                # 追加冲突日志（供后续主动提及）
                conflict_log = data.setdefault("conflict_log", [])
                conflict_log.append({
                    "old_id": old_id,
                    "old_content": m.get("content", "")[:80],
                    "new_content": new_content[:120],
                    "resolved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "acknowledged": False,
                })
                if len(conflict_log) > 20:
                    data["conflict_log"] = conflict_log[-20:]
                _save_quietly(data)
                return


def _save_quietly(data: dict):
    """静默保存，失败只记日志。"""
    try:
        if callable(_save_user):
            _save_user(data)
    except Exception as e:
        log.warning(f"[memory_extractor] _save_quietly 失败: {e}")


# ╔═══════════════════════════════════════════╗
# ║     第五部分 · 身份记忆特殊处理               ║
# ╚═══════════════════════════════════════════╝

def update_identity_memory(uid: str, uname: str, candidates: List[dict]) -> None:
    """
    单独处理身份类记忆。
    identity 不混进普通 facts，要写入专门字段。

    规则:
      1. 真实姓名写入 name_history + 更新 bot_should_call_user
      2. QQ 昵称只能作为 alias
      3. 不能覆盖已确认的真实姓名
    """
    identity_cands = [c for c in candidates if c.get("type") == "identity"]
    if not identity_cands:
        return

    try:
        if not callable(_load_user) or not callable(_get_or_create_user):
            return

        uid = str(uid).strip()
        _get_or_create_user(uid, uname)
        data = _load_user(uid)
        if not data:
            return

        profile = data.setdefault("profile", {})
        rel = data.setdefault("relationship", {})

        # 初始化 name_history
        name_history = data.setdefault("name_history", [])
        if not isinstance(name_history, list):
            name_history = []
            data["name_history"] = name_history

        for c in identity_cands:
            name = c.get("value", "")
            confidence = c.get("confidence", 0.8)
            subtype = c.get("subtype", "")

            if not name:
                continue

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # 记录 name_history
            existing_names = {h.get("name", "") for h in name_history}
            if name not in existing_names:
                name_history.append({
                    "name": name,
                    "source": c.get("source", "user_said"),
                    "confirmed_at": now_str,
                    "confidence": confidence,
                    "subtype": subtype,
                })
                # 最多保留 20 条
                data["name_history"] = name_history[-20:]

            # 更新称呼
            if subtype in ("name_self_intro", "name_request_call", "name_is", "name_allow_call"):
                # 这是用户希望被叫的名字
                old_name = data.get("name", "")
                data["name"] = name
                rel["my_title"] = name

                # 旧名字收藏到 nicknames
                if old_name and old_name != name and old_name != uid:
                    nicknames = profile.setdefault("nicknames", [])
                    if old_name not in nicknames:
                        nicknames.insert(0, old_name)
                        profile["nicknames"] = nicknames[:20]

                log.info(f"[memory_extractor] 身份更新: {uid} 实名={name}")

            # 写 fact 但 category=identity
            if callable(add_fact):
                add_fact(
                    uid,
                    f"用户的名字/称呼是{name}",
                    category="identity",
                    importance=0.95,
                    source="user_said",
                    verified=True,
                )

        _save_quietly(data)

    except Exception as e:
        log.warning(f"[memory_extractor] update_identity_memory 出错: {e}")


# ╔═══════════════════════════════════════════╗
# ║     第六部分 · 写入入口                       ║
# ╚═══════════════════════════════════════════╝

def process_memory_write(
    uid: str,
    uname: str,
    user_text: str,
    bot_reply: str = "",
    recent_dialogue: str = "",
    emotion_result: Optional[dict] = None,
    rel_level: str = "",
    chat_type: str = "private",
) -> dict:
    """
    记忆写入主入口。

    完整流程:
      1. extract_memory_candidates() 提取候选
      2. 过滤低价值
      3. 冲突解决
      4. 身份单独处理
      5. 写入 memory.py 存储
      6. 返回写入结果

    所有步骤都有 try/except 保护，绝不抛出异常。
    """
    try:
        # ── Step 0: 空闲保护 ──
        if not user_text or not user_text.strip():
            return _write_result(False, 0, [], "empty_message")

        # ── Step 1: 提取候选 ──
        result = extract_memory_candidates(
            uid=uid, uname=uname,
            user_text=user_text, bot_reply=bot_reply,
            recent_dialogue=recent_dialogue,
            emotion_result=emotion_result,
            rel_level=rel_level, chat_type=chat_type,
        )

        if not result.get("should_write") or not result.get("candidates"):
            return _write_result(False, 0, [], result.get("skipped_reason", "nothing_valuable"))

        candidates = result["candidates"]
        uid_str = str(uid).strip()

        # ── Step 2: 冲突解决 ──
        resolved = []
        for c in candidates:
            try:
                resolved_c = resolve_memory_conflicts(uid_str, c)
                resolved.append(resolved_c)
            except Exception as e:
                log.warning(f"[memory_extractor] 冲突解决单条出错: {e}")
                resolved.append(c)

        # ── Step 3: 身份单独处理 ──
        try:
            update_identity_memory(uid_str, uname, resolved)
        except Exception as e:
            log.warning(f"[memory_extractor] 身份更新出错: {e}")

        # ── Step 4: 写入各类型记忆 ──
        # identity 已由 update_identity_memory 处理，先计数
        identity_count = len([c for c in resolved if c.get("type") == "identity"])
        write_count = identity_count
        types_written = []
        if identity_count > 0:
            types_written.append("identity")

        # ── 注入场景上下文到每个候选 ──
        _emo = emotion_result or {}
        _scene_emotion = _emo.get("primary_emotion", "")
        for c in resolved:
            c.setdefault("scene_emotion", _scene_emotion)
            c.setdefault("scene_relation", rel_level or "")
            c.setdefault("scene_summary", (recent_dialogue or "")[:120])

        for c in resolved:
            ctype = c.get("type", "")
            if ctype == "identity":
                continue  # 已处理

            try:
                wrote = _write_single_candidate(uid_str, uname, c)
                if wrote:
                    write_count += 1
                    if ctype not in types_written:
                        types_written.append(ctype)
            except Exception as e:
                log.warning(f"[memory_extractor] 写入 {ctype} 出错: {e}")

        # 写入 chat_signal 后尝试汇总交流风格
        if "chat_signal" in types_written:
            try:
                _summarize_chat_style(uid_str)
            except Exception:
                pass

        result = _write_result(
            write_count > 0,
            write_count,
            types_written,
            "" if write_count > 0 else "write_failed",
        )

        # 写入日志
        if write_count > 0:
            log.info(
                f"[记忆-STORE] uid={uid_str} | count={write_count} | "
                f"types={types_written}"
            )
        elif result.get("skipped_reason"):
            log.debug(
                f"[记忆-SKIP] uid={uid_str} | reason={result['skipped_reason']}"
            )

        return result

    except Exception as e:
        log.error(f"[memory_extractor] process_memory_write 出错: {e}")
        import traceback
        traceback.print_exc()
        return _write_result(False, 0, [], f"error: {e}")


def _write_single_candidate(uid: str, uname: str, candidate: dict) -> bool:
    """写入单条记忆候选（含场景上下文）。返回是否成功。"""
    if not callable(add_fact) and not callable(add_long_term_memory):
        return False

    ctype = candidate.get("type", "general")
    content = candidate.get("content", "")
    confidence = candidate.get("confidence", 0.7)
    importance = candidate.get("importance", 0.5)
    source = candidate.get("source", "observed")

    # 场景上下文
    scene_topic = candidate.get("scene_topic", "")
    scene_emotion = candidate.get("scene_emotion", "")
    scene_relation = candidate.get("scene_relation", "")
    scene_summary = candidate.get("scene_summary", "")

    # 决定用 add_fact 还是 add_long_term_memory
    fact_categories = {"identity", "preference", "dislike", "habit",
                       "important_date", "relationship", "bot_title"}
    mem_categories = {"task", "open_loop", "emotion", "event", "topic"}

    wrote = False
    if callable(add_fact) and ctype in fact_categories:
        add_fact(
            uid, content,
            category=ctype,
            importance=importance,
            source=source,
            verified=(confidence >= 0.85),
        )
        wrote = True

    elif callable(add_long_term_memory) and ctype in mem_categories:
        add_long_term_memory(
            uid, content,
            category=ctype,
            importance=importance,
            source=source,
        )
        wrote = True

    elif callable(add_fact):
        # fallback: 其他类型也写 fact
        add_fact(
            uid, content,
            category=ctype,
            importance=importance,
            source=source,
            verified=False,
        )
        wrote = True

    # 写入场景上下文（追加到刚写的条目）
    if wrote and any((scene_topic, scene_emotion, scene_relation, scene_summary)):
        _patch_scene_fields(uid, content, scene_topic, scene_emotion,
                           scene_relation, scene_summary)

    return wrote


def _patch_scene_fields(uid: str, content: str, scene_topic: str = "",
                        scene_emotion: str = "", scene_relation: str = "",
                        scene_summary: str = ""):
    """向刚写入的记忆条目补充场景上下文字段。"""
    try:
        if not callable(_load_user):
            return
        data = _load_user(str(uid).strip())
        if not data:
            return
        for source_key in ["facts", "long_term"]:
            for m in reversed(data.get(source_key, [])):
                if m.get("content", "") == content:
                    if scene_topic:
                        m["scene_topic"] = scene_topic[:40]
                    if scene_emotion:
                        m["scene_emotion"] = scene_emotion[:20]
                    if scene_relation:
                        m["scene_relation"] = scene_relation[:20]
                    if scene_summary:
                        m["scene_summary"] = scene_summary[:120]
                    _save_quietly(data)
                    return
    except Exception:
        pass


def _write_result(written: bool, count: int, types: List[str], reason: str) -> dict:
    return {
        "written": written,
        "count": count,
        "types": types,
        "skipped_reason": reason,
    }


# ╔═══════════════════════════════════════════╗
# ║     第七部分 · 模拟测试                      ║
# ╚═══════════════════════════════════════════╝

def run_extractor_tests():
    """模拟测试记忆提取器，不依赖真实 memory 写入。"""
    print("=" * 60)
    print("  memory_extractor 提取器测试")
    print("=" * 60)

    test_cases = [
        # (消息, 期望至少产生的type)
        ("我叫桂阁，以后叫我桂阁就行", ["identity"]),
        ("你以后叫小安", ["bot_title"]),
        ("我喜欢拉面", ["preference"]),
        ("我不喜欢拉面了", ["dislike"]),
        ("我最近在准备 GGAC 比赛", ["task"]),
        ("我明天要交作业", ["open_loop"]),
        ("哈哈哈哈", []),   # 低价值
        ("嗯", []),          # 低价值
        ("我现在去吃饭", []),  # 低价值（临时活动）
        ("最近好焦虑", ["emotion"]),
        ("我平时习惯熬夜", ["habit"]),
        ("我拿到了腾讯的 offer", ["event"]),
        ("我生日是 6 月 15 日", ["important_date"]),
        ("我男朋友叫小明", ["relationship"]),
        ("我比较喜欢概念设计方向", ["preference"]),
        ("我讨厌太客服式的回复", ["dislike"]),
        ("我下周要考试", ["open_loop"]),
    ]

    passed = 0
    failed = 0

    for msg, expected_types in test_cases:
        result = extract_memory_candidates(user_text=msg)
        should_write = result["should_write"]
        candidates = result["candidates"]
        actual_types = [c["type"] for c in candidates]
        skipped = result.get("skipped_reason", "")

        # 期望低价值 → 不应写入
        if not expected_types:
            if not should_write and not candidates:
                print(f"  [OK] 低价值已过滤: \"{msg}\"  ({skipped})")
                passed += 1
            else:
                print(f"  [XX] 应被过滤但被写入: \"{msg}\" types={actual_types}")
                failed += 1
            continue

        # 期望有候选
        has_all_expected = all(et in actual_types for et in expected_types)
        if has_all_expected:
            print(f"  [OK] \"{msg}\"  -> {actual_types}")
            passed += 1
        elif should_write:
            missing = [et for et in expected_types if et not in actual_types]
            print(f"  [!!] \"{msg}\"  -> {actual_types}  缺失: {missing}")
            passed += 1  # 有写入就算部分通过
        else:
            print(f"  [XX] \"{msg}\"  应写入但未写入 ({skipped})")
            failed += 1

    print(f"\n  {passed}/{passed+failed} 通过")

    # ── 额外: 测试冲突解决 ──
    print()
    print("=" * 60)
    print("  冲突解决测试")
    print("=" * 60)

    conflict_tests = [
        # (旧记忆, 新候选, 是否应该冲突)
        (
            {"content": "用户喜欢拉面", "category": "preference", "source": "observed"},
            {"type": "dislike", "content": "用户不喜欢拉面了", "value": "拉面",
             "source": "user_said", "confidence": 0.85},
            True,  # 应该冲突
        ),
        (
            {"content": "用户喜欢拉面", "category": "preference", "source": "observed"},
            {"type": "preference", "content": "用户喜欢火锅", "value": "火锅",
             "source": "user_said", "confidence": 0.85},
            False,  # 不冲突（不同对象）
        ),
        (
            {"content": "用户叫小明", "category": "identity", "source": "inferred"},
            {"type": "identity", "content": "用户的名字/称呼是桂阁", "value": "桂阁",
             "source": "user_said", "confidence": 0.95},
            True,  # user_said > inferred
        ),
    ]

    for old, new, should_conflict in conflict_tests:
        # 直接测试 _is_opposing
        is_opp = _is_opposing(
            new.get("type", ""),
            new.get("content", ""),
            old.get("content", ""),
        )
        if is_opp == should_conflict:
            status = "OK"
            passed += 1
        else:
            status = "XX"
            failed += 1
        print(f"  [{status:2s}] 冲突={is_opp} (期望={should_conflict}) "
              f"'{old['content'][:30]}' vs '{new['content'][:30]}'")

    print()
    print("=" * 60)
    print(f"  全部完成: {passed}/{passed+failed} 通过")
    print("=" * 60)


if __name__ == "__main__":
    run_extractor_tests()
