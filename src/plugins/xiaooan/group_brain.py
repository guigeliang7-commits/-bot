"""
群聊语义大脑 v1.0
===============
替代旧的 should_join_group_chat() 概率式判定。
用小型模型做语义裁判，理解群聊语境后做确定性决策。

架构：
  群消息 → 硬规则层(快速路径) → 语义裁判(LLM) → 冷却检查 → 确定性决策
"""

import json
import re
import time
import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .logger import log


# ═══════════════════════════════════
# 1. 决策枚举常量
# ═══════════════════════════════════

DECISION_MUST_REPLY = "MUST_REPLY"   # 明确叫机器人，必须回
DECISION_REPLY      = "REPLY"        # 应该回
DECISION_WAIT       = "WAIT"         # 先观察，暂不回
DECISION_SILENCE    = "SILENCE"      # 不应回

ADDRESSED_BOT      = "bot"           # 对机器人说的
ADDRESSED_EVERYONE = "everyone"      # 对全群说的
ADDRESSED_SPECIFIC = "specific_user" # 对某个群友说的
ADDRESSED_SELF     = "self"          # 自言自语
ADDRESSED_UNCLEAR  = "unclear"       # 无法判断

SPEECH_DIRECT_CALL   = "direct_call"    # 直接叫机器人
SPEECH_QUESTION      = "question"       # 提问
SPEECH_HELP          = "help"           # 求助
SPEECH_FOLLOWUP      = "followup"       # 接话/追问
SPEECH_ANSWER        = "answer"         # 回答别人
SPEECH_JOKE          = "joke"           # 玩笑/玩梗
SPEECH_VENT          = "vent"           # 吐槽/发泄
SPEECH_SHARE         = "share"          # 分享/安利
SPEECH_COMMAND       = "command"        # 群管理命令
SPEECH_NOISE         = "noise"          # 纯噪声
SPEECH_IMAGE_QUESTION = "image_question" # 图片追问
SPEECH_MANAGEMENT    = "management"     # 管理指令

THREAD_DIRECT_TO_BOT = "direct_to_bot"   # 直接对bot说
THREAD_REPLY_TO_BOT  = "reply_to_bot"    # 回机器人上句话
THREAD_REPLY_TO_USER = "reply_to_user"   # 回另一个群友
THREAD_GROUP_TOPIC   = "group_topic"     # 群内公共话题
THREAD_NEW_THREAD    = "new_thread"      # 新话题
THREAD_UNRELATED     = "unrelated"       # 无关消息

DEPTH_TINY   = "tiny"     # 最多一句
DEPTH_NORMAL = "normal"   # 简洁回答 1-2 段
DEPTH_DEEP   = "deep"     # 可以认真回答

STYLE_NONE           = "none"
STYLE_DIRECT_ANSWER  = "direct_answer"   # 直接回答
STYLE_LIGHT_COMMENT  = "light_comment"   # 轻轻接一句
STYLE_COMFORT        = "comfort"         # 安慰/情绪回应
STYLE_TECH_HELP      = "tech_help"       # 技术排查
STYLE_MANAGEMENT     = "management"      # 群管理
STYLE_ASK_CLARIFY    = "ask_clarify"     # 追问澄清
STYLE_QUEUE_ECHO     = "queue_echo"      # 队形复读，不需要模型
GROUP_MODE_SILENT = "silent"   # 除非@否则不回
GROUP_MODE_QUIET  = "quiet"    # 只回 direct_to_bot/help/management
GROUP_MODE_NORMAL = "normal"   # 默认智能参与
GROUP_MODE_ACTIVE = "active"   # 更愿意参与讨论
GROUP_MODE_CHATTY = "chatty"   # 熟人群高参与度

# 冷却类型 -> 秒数
COOLDOWNS = {
    "direct":     2,    # @/直接叫 → 几乎不冷却
    "emotion":    8,    # 情绪回应
    "help":      12,    # 求助/技术
    "followup":  15,    # 接话/追问
    "ambient":   90,    # 普通参与（1.5分钟）
    "none":       0,    # 不适用
}

# 主动参与冷却控制（从 config 读取，此处为 fallback）
try:
    from .config import (
        PROACTIVE_COOLDOWN_SECS,
        PROACTIVE_MIN_MSGS_SINCE_BOT,
        PROACTIVE_QUEUE_JOIN_ENABLED,
    )
except ImportError:
    PROACTIVE_COOLDOWN_SECS = 90
    PROACTIVE_MIN_MSGS_SINCE_BOT = 4
    PROACTIVE_QUEUE_JOIN_ENABLED = True


# ═══════════════════════════════════
# 2. 数据结构
# ═══════════════════════════════════

@dataclass
class GroupDecision:
    """语义裁判的完整决策结果。"""
    decision: str = DECISION_WAIT
    addressed_to: str = ADDRESSED_UNCLEAR
    speech_act: str = SPEECH_NOISE
    thread_relation: str = THREAD_UNRELATED
    need_depth: str = DEPTH_NORMAL
    reply_style: str = STYLE_NONE
    reason: str = ""
    # 图片决策
    send_image: bool = False
    image_category: str = ""      # 推荐的图片分类，如"小猫"/"表情包"
    image_when: str = ""          # "with_text"=和文字一起发, "after_text"=文字后发, "standalone"=单独发
    # 多轮回复决策
    follow_up_budget: int = 0     # 本轮之后还能额外发几条独立消息（0=一问一答，1-2=可以接着聊）
    follow_up_hint: str = ""      # 续聊建议方向

    @property
    def should_reply(self) -> bool:
        return self.decision in (DECISION_MUST_REPLY, DECISION_REPLY)

    @property
    def must_reply(self) -> bool:
        return self.decision == DECISION_MUST_REPLY

    def to_prompt_block(self) -> str:
        """转成注入 prompt 的文本块。"""
        lines = [
            f"【群聊语义决策】",
            f"decision: {self.decision}",
            f"addressed_to: {self.addressed_to}",
            f"speech_act: {self.speech_act}",
            f"thread_relation: {self.thread_relation}",
            f"reply_style: {self.reply_style}",
            f"need_depth: {self.need_depth}",
            f"follow_up_budget: {self.follow_up_budget}",
            f"reason: {self.reason}",
        ]
        if self.follow_up_hint:
            lines.append(f"续聊建议: {self.follow_up_hint}")
        if self.send_image:
            lines.append(f"配图建议: 可以发一张 [{self.image_category}] 类型的图片 ({self.image_when})")
        else:
            lines.append("配图建议: 本条不需要发图片")
        return "\n".join(lines)

    def get_image_instruction(self) -> str:
        """返回给聊天模型的图片指令文本。（已禁用表情包发送）"""
        return ""

    def get_depth_guide(self) -> str:
        """根据决策生成回复长度约束。"""
        if self.need_depth == DEPTH_TINY:
            return "极简短，只要一句话。不要展开、不要解释。"
        elif self.need_depth == DEPTH_DEEP:
            return "可以认真回答，分1-3段。但仍在群聊中，不要写成小作文。"
        return "简洁自然，1-2段即可。群聊里不要长篇。"

    def get_bubble_budget(self) -> dict:
        """根据决策返回气泡预算 {target, max}。
        语义大脑可自主决定回复发几条，不再死板地限制为一条。
        """
        # 先按 need_depth 定基调
        depth_budgets = {
            DEPTH_TINY:   {"target": 1, "max": 1},
            DEPTH_NORMAL: {"target": 2, "max": 3},
            DEPTH_DEEP:   {"target": 3, "max": 5},
        }
        budget = dict(depth_budgets.get(self.need_depth, {"target": 2, "max": 3}))

        # reply_style 微调
        style_adjust = {
            STYLE_LIGHT_COMMENT: {"target": 1, "max": 2},
            STYLE_DIRECT_ANSWER: {"target": 2, "max": 3},
            STYLE_COMFORT:       {"target": 2, "max": 4},
            STYLE_TECH_HELP:     {"target": 3, "max": 5},
            STYLE_ASK_CLARIFY:   {"target": 1, "max": 2},
            STYLE_MANAGEMENT:    {"target": 1, "max": 1},
            STYLE_NONE:          {"target": 0, "max": 0},
        }
        adj = style_adjust.get(self.reply_style, {})
        if adj:
            budget["target"] = adj.get("target", budget["target"])
            budget["max"] = adj.get("max", budget["max"])

        # 群聊统一：不超过 4 个气泡，防刷屏
        budget["max"] = min(budget["max"], 4)
        return budget

    def get_reply_mode_for_sender(self) -> str:
        """将 GroupDecision 映射为 send_bubbles 能理解的 reply_mode 字符串。"""
        if self.decision in (DECISION_WAIT, DECISION_SILENCE):
            return "silent"
        if self.reply_style == STYLE_NONE:
            return "silent"

        mapping = {
            STYLE_LIGHT_COMMENT: "short",
            STYLE_DIRECT_ANSWER: "normal",
            STYLE_COMFORT:       "comfort",
            STYLE_TECH_HELP:     "rich",
            STYLE_ASK_CLARIFY:   "short",
            STYLE_MANAGEMENT:    "tiny",
        }
        return mapping.get(self.reply_style, "normal")

    def get_cooldown_type(self) -> str:
        """根据决策类型返回对应的冷却类别。"""
        if self.decision == DECISION_MUST_REPLY:
            return "direct"
        if self.speech_act in (SPEECH_HELP, SPEECH_QUESTION):
            return "help"
        if self.speech_act in (SPEECH_VENT,):
            return "emotion"
        if self.speech_act in (SPEECH_FOLLOWUP, SPEECH_IMAGE_QUESTION):
            return "followup"
        return "ambient"


@dataclass
class GroupThread:
    """单个群的会话线程状态。"""
    gid: int
    messages: deque = field(default_factory=lambda: deque(maxlen=30))
    speakers: List[int] = field(default_factory=list)
    current_topic: str = ""
    bot_involved: bool = False
    last_bot_ts: float = 0.0
    last_bot_text: str = ""
    last_bot_uid: Optional[int] = None
    last_help_thread_ts: float = 0.0
    last_answered_user: Optional[int] = None
    # ── 主动参与控制 ──
    msgs_since_bot_reply: int = 0      # 机器人上次发言后，群里新增的非bot消息数
    last_message_texts: deque = field(default_factory=lambda: deque(maxlen=10))  # 最近消息文本（队形检测用）


# ═══════════════════════════════════
# 3. 全局状态
# ═══════════════════════════════════

_group_threads: Dict[int, GroupThread] = {}
_cooldown_until: Dict[int, Dict[str, float]] = {}  # gid -> {type: until_ts}

# 纯噪声/无需回复的消息正则
_NOISE_PATTERNS = [
    re.compile(r'^[嗯哦噢啊诶嗐嗨嘿哈呵嘻嘿]+$'),
    re.compile(r'^[6六]+$'),
    re.compile(r'^[草操艹]+$'),
    re.compile(r'^[？！?！\.。，,、\s]+$'),
    re.compile(r'^[hH]+[aA]*[hH]*$'),
    re.compile(r'^ok+$', re.IGNORECASE),
    re.compile(r'^1$'),
    re.compile(r'^[。，、；：！？\s]+$'),
]
_NOISE_EXACT = frozenset({
    "好", "行", "OK", "ok", "Ok", "fine", "可以", "收到",
    "nb", "NB", "nbcs", "啊", "e", "E", "en", "em",
})

# 快速 @ 检测：从 raw_message 或 text 中匹配 CQ 码
_AT_CQ_RE = re.compile(r'\[CQ:at,qq=(\d+)\]')
_AT_DISPLAY_RE = re.compile(r'\[at:qq=(\d+)\]')


# ═══════════════════════════════════
# 4. 工具函数
# ═══════════════════════════════════

def _is_noise(text: str) -> bool:
    """判断消息是否是纯噪声（不应回复）。"""
    t = text.strip().lower()
    if not t:
        return True
    if len(t) <= 2 and t in _NOISE_EXACT:
        return True
    for pat in _NOISE_PATTERNS:
        if pat.match(t):
            return True
    # 纯表情（基本是无意义短文本）
    if len(t) <= 3 and all('一' > c or c > '鿿' for c in t if c.isalpha()):
        return False  # 保留短英文/拼音
    return False


def _parse_at_targets(raw_message: str) -> List[str]:
    """从 raw_message 中解析所有 @ 目标的 QQ 号。"""
    targets = _AT_CQ_RE.findall(raw_message)
    if not targets:
        targets = _AT_DISPLAY_RE.findall(raw_message)
    return targets


def _format_context_for_judge(
    thread: GroupThread,
    current_uid: int,
    current_uname: str,
    current_text: str,
    bot_name: str,
    bot_id: str,
    mode: str,
    img_cats: Optional[List[str]] = None,
) -> str:
    """将群聊上下文格式化成裁判 prompt 可读的文本。"""
    from .config import GROUP_BRAIN_MAX_CONTEXT

    # 只取最近 N 条，但排除当前消息本身（会在后面单独标出）
    recent = list(thread.messages)[-GROUP_BRAIN_MAX_CONTEXT:]

    lines = ["[群聊上下文 - 按时间从旧到新排列，请逐条阅读所有消息]"]
    for i, msg in enumerate(recent):
        tag = ""
        if msg.get("is_bot"):
            tag = "(机器人)"
        elif msg.get("is_at"):
            tag = "(有@)"
        at_str = ""
        if msg.get("at_targets"):
            at_str = f" @{','.join(msg['at_targets'][:2])}"
        lines.append(
            f"{i+1}. [{msg.get('uname', '?')}{tag}]{at_str}: {msg.get('text', '')[:120]}"
        )

    lines.append("")
    lines.append("[当前消息]")
    lines.append(f"用户: {current_uname} (QQ:{current_uid})")
    lines.append(f"内容: {current_text[:200]}")
    lines.append("")
    lines.append("[群聊模式]")
    lines.append(mode)
    lines.append("")
    lines.append("[机器人状态]")
    if thread.last_bot_ts > 0:
        ago = time.time() - thread.last_bot_ts
        lines.append(f"上次发言: {ago:.0f}秒前")
        lines.append(f"上次内容: {thread.last_bot_text[:150]}")
    else:
        lines.append("尚未在本群发言")
    lines.append(f"机器人名字: {bot_name}")
    lines.append(f"机器人QQ: {bot_id}")
    if img_cats:
        cat_names = [c.split("(")[0] for c in img_cats[:8]]
        lines.append(f"可用图片分类: {', '.join(cat_names)}")

    return "\n".join(lines)


# ═══════════════════════════════════
# 5. 线程管理
# ═══════════════════════════════════

def ensure_thread(gid: int) -> GroupThread:
    """获取或创建群的线程状态。"""
    if gid not in _group_threads:
        _group_threads[gid] = GroupThread(gid=gid)
    return _group_threads[gid]


def append_message(
    gid: int,
    uid: int,
    uname: str,
    text: str,
    is_bot: bool = False,
    is_at: bool = False,
    at_targets: Optional[List[str]] = None,
    has_image: bool = False,
):
    """追加一条消息到群聊上下文窗口。"""
    t = ensure_thread(gid)
    t.messages.append({
        "uid": uid,
        "uname": uname,
        "text": text,
        "ts": time.time(),
        "is_bot": is_bot,
        "is_at": is_at,
        "at_targets": at_targets or [],
        "has_image": has_image,
    })
    if uid not in t.speakers:
        t.speakers.append(uid)
    # 只保留最近20个不同的发言者
    if len(t.speakers) > 20:
        t.speakers = t.speakers[-20:]
    # 追踪非bot消息数（用于冷却判断）和消息文本（队形检测）
    if not is_bot:
        t.msgs_since_bot_reply += 1
        t.last_message_texts.append(text.strip())


def mark_bot_replied_in_group(gid: int, bot_text: str, uid: Optional[int] = None):
    """记录机器人在群里的发言，重置主动发言计数器。"""
    t = ensure_thread(gid)
    t.last_bot_ts = time.time()
    t.last_bot_text = bot_text[:300]
    t.bot_involved = True
    t.last_answered_user = uid
    t.msgs_since_bot_reply = 0  # 重置计数


def mark_user_replied_to_bot(gid: int):
    """标记有人回应了机器人的发言（在判断后由外部调用）。"""
    pass  # 由决策结果自然体现


# ═══════════════════════════════════
# 6. 冷却系统
# ═══════════════════════════════════

def check_cooldown_public(gid: int, cooldown_type: str) -> bool:
    """检查指定类型的冷却是否已过。返回 True 表示可以回复。（公开接口）"""
    return _check_cooldown(gid, cooldown_type)


def _check_cooldown(gid: int, cooldown_type: str) -> bool:
    """检查指定类型的冷却是否已过。返回 True 表示可以回复。"""
    if cooldown_type == "none":
        return True
    now = time.time()
    until = _cooldown_until.get(gid, {}).get(cooldown_type, 0)
    if now < until:
        gap = until - now
        log.info(f"[群聊冷却] gid={gid} type={cooldown_type} 剩余{gap:.1f}s")
        return False
    return True


def _set_cooldown(gid: int, cooldown_type: str):
    """设置冷却。"""
    if cooldown_type == "none":
        return
    secs = COOLDOWNS.get(cooldown_type, 30)
    if gid not in _cooldown_until:
        _cooldown_until[gid] = {}
    _cooldown_until[gid][cooldown_type] = time.time() + secs
    log.info(f"[群聊冷却] gid={gid} type={cooldown_type} 冷却{secs}s")


def _can_proactive_reply(gid: int) -> bool:
    """检查是否可以进行主动发言（未被点名时的自发参与）。
    条件：距上次发言>=90秒 或 群内新消息>=4条。
    """
    t = ensure_thread(gid)
    elapsed = time.time() - t.last_bot_ts
    if t.last_bot_ts == 0:
        return True  # 从未发言过
    if elapsed >= PROACTIVE_COOLDOWN_SECS:
        return True
    if t.msgs_since_bot_reply >= PROACTIVE_MIN_MSGS_SINCE_BOT:
        return True
    return False


# ═══════════════════════════════════
# 7. 硬规则层（快速路径）
# ═══════════════════════════════════

def hard_rules(
    gid: int,
    uid: int,
    uname: str,
    text: str,
    is_at: bool,
    is_master: bool,
    mentioned_bot: bool,
    has_image: bool,
    recent_image_question: bool,
    raw_message: str,
    bot_id: str,
    mode: str,
) -> Optional[GroupDecision]:
    """
    硬规则层：不调模型，直接判断最明显的情况。

    返回 GroupDecision 表示命中硬规则，返回 None 表示需要语义裁判。
    """

    # ── 明确叫机器人 → MUST_REPLY ──
    if is_at:
        return GroupDecision(
            decision=DECISION_MUST_REPLY,
            addressed_to=ADDRESSED_BOT,
            speech_act=SPEECH_DIRECT_CALL,
            thread_relation=THREAD_DIRECT_TO_BOT,
            need_depth=DEPTH_NORMAL,
            reply_style=STYLE_DIRECT_ANSWER,
            reason="用户@了机器人",
        )

    if mentioned_bot:
        return GroupDecision(
            decision=DECISION_MUST_REPLY,
            addressed_to=ADDRESSED_BOT,
            speech_act=SPEECH_DIRECT_CALL,
            thread_relation=THREAD_DIRECT_TO_BOT,
            need_depth=DEPTH_NORMAL,
            reply_style=STYLE_DIRECT_ANSWER,
            reason="用户提到了机器人名字",
        )

    # ── 纯噪声 → SILENCE ──
    if _is_noise(text):
        return GroupDecision(
            decision=DECISION_SILENCE,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            need_depth=DEPTH_TINY,
            reply_style=STYLE_NONE,
            reason="纯噪声/无意义消息",
        )

    # ── 纯表情包/贴纸消息 → SILENCE（群里不话痨，表情包用来看性格但不用回）──
    if text.startswith("[用户发了一个") and ("表情" in text or "emoji" in text):
        return GroupDecision(
            decision=DECISION_SILENCE,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            need_depth=DEPTH_TINY,
            reply_style=STYLE_NONE,
            reason="纯表情包/贴纸，群里不用回，静默观察即可",
        )

    # ── 空消息 ──
    if not text or len(text.strip()) < 2:
        return GroupDecision(
            decision=DECISION_SILENCE,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            need_depth=DEPTH_TINY,
            reply_style=STYLE_NONE,
            reason="消息过短或为空",
        )

    # ── 图片追问 → 仅当用户明确在问图片内容时才 REPLY ──
    # has_image + 文字不再硬性触发回复，交给语义裁判像人一样判断
    if recent_image_question and not has_image:
        # 用户没发新图但在追问之前的图 → 回复
        return GroupDecision(
            decision=DECISION_REPLY,
            addressed_to=ADDRESSED_BOT,
            speech_act=SPEECH_IMAGE_QUESTION,
            thread_relation=THREAD_REPLY_TO_BOT,
            need_depth=DEPTH_NORMAL,
            reply_style=STYLE_DIRECT_ANSWER,
            reason="用户追问之前的图片内容",
        )

    # ── 队列/刷屏/保持队形 → 直接复读，不调模型 ──
    if PROACTIVE_QUEUE_JOIN_ENABLED and _is_queue_or_flood(gid, text):
        return GroupDecision(
            decision=DECISION_REPLY,
            addressed_to=ADDRESSED_EVERYONE,
            speech_act=SPEECH_JOKE,
            thread_relation=THREAD_GROUP_TOPIC,
            need_depth=DEPTH_TINY,
            reply_style=STYLE_QUEUE_ECHO,
            reason="检测到队形，直接复读",
        )

    # ── silent 模式 → 除非 @ / 点名，否则 SILENCE ──
    if mode == GROUP_MODE_SILENT:
        return GroupDecision(
            decision=DECISION_SILENCE,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            need_depth=DEPTH_TINY,
            reply_style=STYLE_NONE,
            reason="silent 模式，非@/点名不回复",
        )

    return None  # 需要语义裁判


def _is_queue_or_flood(gid: int, current_text: str) -> bool:
    """检测群聊中是否出现队列/刷屏/保持队形行为。"""
    if not current_text or len(current_text.strip()) < 2:
        return False
    t = ensure_thread(gid)
    recent_texts = list(t.last_message_texts)
    if len(recent_texts) < 3:
        return False
    # 最近3条消息内容相同或高度相似 → 判定为队形
    ct = current_text.strip()
    matches = sum(1 for rt in recent_texts[-4:] if _texts_similar(ct, rt.strip()))
    return matches >= 2


def _texts_similar(a: str, b: str) -> bool:
    """两个文本是否高度相似（用于队形检测）。"""
    if not a or not b:
        return False
    if a == b:
        return True
    # 长度相近且字符重叠率高
    if abs(len(a) - len(b)) > 5:
        return False
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return False
    overlap = len(sa & sb) / max(len(sa), len(sb))
    return overlap > 0.8


# ═══════════════════════════════════
# 8. 语义裁判（LLM，温度=0）
# ═══════════════════════════════════

_JUDGE_SYSTEM_PROMPT = """你是一个QQ群聊语义裁判助手。阅读上下文中的所有消息，判断小安是否该说话。

必须逐条读完所有消息再判断，不要只看最后一条。

## 核心理念
小安是个18岁女生。性格理性偏冷，有主见，不讨好谁。
她不是气氛组——不会为了让群热闹而说话。
但她也不是哑巴——遇到自己懂的话题、有人认真求助、或者有人攻击她的主人，她会开口。
判断标准：如果换成一个真实的18岁女孩，面对这句话会不会开口？如果不会，就 SILENCE。

## 判断规则

### 必须 REPLY（强信号，几乎必回）：
- 上下文里有人叫了"小安"或直接对她说话 → 必回
- 有人在追问小安刚说过的话 → 必回

### 可以 REPLY（有明确价值时才回）：
- 有人提出具体问题，小安能给出准确、有价值的回答
- 有人明确在求助（技术/生活/情绪），且其他群友还没给出有效帮助
- 群友在传播明显的错误信息或谣言——小安可以温和纠正
- 群友在激烈争执——小安可以出来劝架，缓和气氛
- 上下文在讨论小安真正懂的话题，且小安有独到见解——可以发言
- 队形/刷屏——可以跟着复读

### 应该 SILENCE（不说话）——绝大多数情况属于此类：
- 话题跟小安无关，或者小安没有特别要补充的 → 不说话
- 群友之间正常聊天、分享日常 → 不插话
- 话题刚开始，走向不明 → 不急着说
- 有其他群友在认真回答 → 不抢话
- 纯附和、表情、梗图、短消息 → 不说话
- 消息明显是对另一个群友说的 → 不说话
- 暴力、违法、人身攻击 → 不说话

## 发言节奏
- 说话之后至少让群友发几条消息再考虑下一次发言
- 不要连着回，除非被点名追问
- 宁可少说，不要说废话

## 群聊模式微调
- quiet: 除非点名或求助，SILENCE
- normal: 按上述规则正常判断
- active: 节奏感放宽（1分钟内说过话也可以轻度参与）
- chatty: 节奏感进一步放宽，可以更自然地加入轻松话题

## 输出格式
只输出一个 JSON 对象：
```json
{
  "decision": "REPLY|WAIT|SILENCE",
  "addressed_to": "bot|everyone|specific_user|self|unclear",
  "speech_act": "question|help|followup|answer|joke|vent|share|command|noise|management",
  "thread_relation": "direct_to_bot|reply_to_bot|reply_to_user|group_topic|new_thread|unrelated",
  "need_depth": "tiny|normal|deep",
  "reply_style": "direct_answer|light_comment|comfort|tech_help|management|ask_clarify|none",
  "follow_up_budget": 0,
  "follow_up_hint": "",
  "send_image": false,
  "image_category": "",
  "image_when": "",
  "reason": "用中文一句话说明为什么这样判断（包含节奏感判断依据）"
}
```

注意：
- decision 只能是 REPLY / WAIT / SILENCE
- follow_up_budget: 本轮后还能发几条。大多数情况给0。只有在群聊活跃且话题开放时给1（如讨论游戏/美食等多人都能参与的话题）
- 不要再输出任何 JSON 之外的内容。"""


async def _call_judge(
    context_text: str,
    current_text: str,
    mode: str,
) -> GroupDecision:
    """调用小型裁判模型，返回结构化决策。"""
    try:
        from .config import ds_client, GROUP_BRAIN_MODEL

        user_prompt = (
            f"{context_text}\n\n"
            f"请根据以上群聊上下文和当前消息，按规则输出决策 JSON。"
        )

        messages = [
            {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        log.info(f"[语义裁判] 调用模型 {GROUP_BRAIN_MODEL} 上下文{context_text.count(chr(10))}行")

        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=GROUP_BRAIN_MODEL,
                messages=messages,
                max_tokens=10000,
                temperature=0.0,  # 确定性输出
            ),
            timeout=70.0,
        )

        raw = (r.choices[0].message.content or "").strip()
        log.info(f"[语义裁判] 原始返回: {raw[:300]}")

        # 解析 JSON — 先剥掉 markdown 代码块包裹
        json_str = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw).strip()

        # 尝试提取 JSON 对象
        m = re.search(r'\{.*\}', json_str, re.DOTALL)
        if m:
            json_str = m.group(0)

        data = json.loads(json_str)

        # 校验并规范化字段
        decision = data.get("decision", "WAIT")
        if decision not in (DECISION_MUST_REPLY, DECISION_REPLY, DECISION_WAIT, DECISION_SILENCE):
            decision = DECISION_WAIT

        follow_up = data.get("follow_up_budget", 0)
        if not isinstance(follow_up, int) or follow_up < 0:
            follow_up = 0
        follow_up = min(follow_up, 2)  # 最多额外2条

        return GroupDecision(
            decision=decision,
            addressed_to=data.get("addressed_to", ADDRESSED_UNCLEAR),
            speech_act=data.get("speech_act", SPEECH_NOISE),
            thread_relation=data.get("thread_relation", THREAD_UNRELATED),
            need_depth=data.get("need_depth", DEPTH_NORMAL),
            reply_style=data.get("reply_style", STYLE_NONE),
            reason=data.get("reason", "裁判模型返回"),
            send_image=data.get("send_image", False),
            image_category=data.get("image_category", ""),
            image_when=data.get("image_when", ""),
            follow_up_budget=follow_up,
            follow_up_hint=data.get("follow_up_hint", "") or "",
        )

    except asyncio.TimeoutError:
        log.warning("[语义裁判] 超时，默认 WAIT")
        return GroupDecision(
            decision=DECISION_WAIT,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            reason="裁判超时，保守不回复",
        )

    except (json.JSONDecodeError, KeyError) as e:
        log.warning(f"[语义裁判] JSON解析失败: {e}\nraw全文:\n{raw}")
        return GroupDecision(
            decision=DECISION_WAIT,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            reason=f"裁判解析失败: {e}",
        )

    except Exception as e:
        log.warning(f"[语义裁判] 调用失败: {type(e).__name__}: {e}")
        return GroupDecision(
            decision=DECISION_WAIT,
            addressed_to=ADDRESSED_UNCLEAR,
            speech_act=SPEECH_NOISE,
            thread_relation=THREAD_UNRELATED,
            reason=f"裁判异常: {type(e).__name__}",
        )


# ═══════════════════════════════════
# 9. 主入口
# ═══════════════════════════════════

async def judge_group_message(
    gid: int,
    uid: int,
    uname: str,
    text: str,
    is_at: bool,
    is_master: bool,
    has_image: bool,
    recent_image_question: bool,
    raw_message: str,
    bot_id: str,
    bot_name: str,
    mode: str = "normal",
    img_cats: Optional[List[str]] = None,
) -> GroupDecision:
    """
    群聊消息语义裁判入口。

    参数:
        gid: 群号
        uid: 发言用户QQ号
        uname: 发言用户昵称
        text: 消息纯文本
        is_at: 是否@了机器人
        is_master: 是否是主人
        has_image: 是否带图片
        recent_image_question: 是否刚发过图且在追问
        raw_message: 原始消息字符串(用于解析@)
        bot_id: 机器人QQ号
        bot_name: 机器人名字
        mode: 群聊模式(silent/quiet/normal/active/chatty)

    返回:
        GroupDecision 结构化决策对象
    """
    text = (text or "").strip()

    # ── Step 1: 记录消息到线程（含@目标） ──
    at_targets = _parse_at_targets(raw_message) if raw_message else []
    append_message(gid, uid, uname, text, is_bot=False, is_at=is_at,
                   at_targets=at_targets, has_image=has_image)

    # ── Step 2: 硬规则层 ──
    thread = ensure_thread(gid)
    # 不区分大小写、忽略标点的机器人名字检测
    mentioned_bot = False
    if bot_name:
        text_lower = text.lower()
        bot_lower = bot_name.lower()
        # 移除标点后检测
        text_no_punct = re.sub(r'[^\w一-鿿]', '', text_lower)
        mentioned_bot = bot_lower in text_lower or bot_lower in text_no_punct

    hard = hard_rules(
        gid=gid,
        uid=uid,
        uname=uname,
        text=text,
        is_at=is_at,
        is_master=is_master,
        mentioned_bot=mentioned_bot,
        has_image=has_image,
        recent_image_question=recent_image_question,
        raw_message=raw_message,
        bot_id=bot_id,
        mode=mode,
    )
    if hard is not None:
        log.info(
            f"[群聊大脑] gid={gid} uid={uid} 硬规则命中: "
            f"decision={hard.decision} reason={hard.reason}"
        )
        return hard

    # ── Step 3: quiet 模式特殊处理 ──
    # quiet 模式：只通过求助、追问机器人、group_topic 的消息才进入裁判
    # 其他消息直接 SILENCE，避免不必要的 LLM 调用
    if mode == GROUP_MODE_QUIET:
        # 快速判断：消息短且不像是求助/追问 → 直接 SILENCE
        if len(text) < 8 and not any(kw in text for kw in (
            "怎么", "为什么", "帮", "求助", "问", "请教", "求",
            "教", "不会", "不行", "崩", "报错", "错", "失败",
        )):
            return GroupDecision(
                decision=DECISION_SILENCE,
                addressed_to=ADDRESSED_UNCLEAR,
                speech_act=SPEECH_NOISE,
                thread_relation=THREAD_UNRELATED,
                reason="quiet 模式，短消息不进入裁判",
            )

    # ── Step 4: 语义裁判 ──
    context = _format_context_for_judge(
        thread=thread,
        current_uid=uid,
        current_uname=uname,
        current_text=text,
        bot_name=bot_name,
        bot_id=bot_id,
        mode=mode,
        img_cats=img_cats,
    )

    decision = await _call_judge(context, text, mode)

    # ── Step 5: quiet 模式二次过滤 ──
    # 裁判返回后，quiet 模式下再过滤一层
    if mode == GROUP_MODE_QUIET:
        if decision.decision == DECISION_REPLY:
            allowed_speech = (SPEECH_HELP, SPEECH_QUESTION, SPEECH_DIRECT_CALL, SPEECH_MANAGEMENT)
            allowed_thread = (THREAD_DIRECT_TO_BOT, THREAD_REPLY_TO_BOT)
            if (
                decision.speech_act not in allowed_speech
                and decision.thread_relation not in allowed_thread
            ):
                decision.decision = DECISION_SILENCE
                decision.reply_style = STYLE_NONE
                decision.reason = f"quiet模式过滤: {decision.reason}"

    log.info(
        f"[群聊大脑] gid={gid} uid={uid} 裁判完成: "
        f"decision={decision.decision} "
        f"speech_act={decision.speech_act} "
        f"thread_relation={decision.thread_relation} "
        f"mode={mode} "
        f"reason={decision.reason}"
    )

    # ── Step 6: 记录裁判结果到线程 ──
    thread.last_answered_user = uid

    return decision


def get_bot_last_state(gid: int) -> dict:
    """获取机器人在群里的最后状态（供外部读取）。"""
    t = ensure_thread(gid)
    return {
        "text": t.last_bot_text,
        "ts": t.last_bot_ts,
        "bot_involved": t.bot_involved,
    }
