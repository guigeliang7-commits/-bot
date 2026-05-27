"""小安输出清洗 + 回复多样性控制"""

import re
from collections import Counter

# 预编译 think 标签正则
_THINK_TAG_RE = re.compile(r'', flags=re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r'</?think>', flags=re.IGNORECASE)


def _char_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    inter = sa & sb
    union = sa | sb
    return len(inter) / len(union) if union else 0.0


def clean_reply(text: str) -> str:
    if not text:
        return ""

    text = _THINK_TAG_RE.sub('', text)
    text = _THINK_OPEN_RE.sub('', text)

    text = re.sub(r'\[MEM_SAVE:[^\]]*\]', '', text)
    text = re.sub(r'\[MEM_DEL:[^\]]*\]', '', text)
    text = re.sub(r'\[TOPIC_SAVE:[^\]]*\]', '', text)
    text = re.sub(r'\[PROFILE:[^\]]*\]', '', text)

    text = re.sub(r'^[（(][^）)\n]{1,20}[)）]\s*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'[（(][^）)\n]{1,10}[)）]', '', text)
    text = re.sub(r'\|{2,}>?\s*', '', text)
    text = re.sub(r'\|>', '', text)
    text = re.sub(r'\[沉默\]', '', text)
    text = re.sub(r'\[NEXT\]', '\n\n', text, flags=re.IGNORECASE)
    text = re.sub(r'等等\.{2,}\s*', '', text)
    text = re.sub(r'等等…+\s*', '', text)
    text = re.sub(r'^#{1,}\s*', '', text, flags=re.MULTILINE)
    text = re.sub(r'\n{3,}', '\n\n', text)

    text = re.sub(r'作为(一个|一名)?AI.*?[，。]', '', text)
    text = re.sub(r'我(只是|是一个)(AI|人工智能|语言模型).*?[，。]', '', text)
    text = re.sub(r'我理解你的感受[，。]?\s*', '', text)

    lines = [line.strip() for line in text.split('\n')]
    text = '\n'.join(lines)
    return text.strip()


def is_reply_repetitive(sid: str, new_reply: str) -> bool:
    from .state import recent_replies
    history = list(recent_replies.get(sid, []))
    if not history:
        return False
    for old in history:
        if _char_similarity(old, new_reply) > 0.7:
            return True
        if len(old) > 8 and len(new_reply) > 8 and old[:8] == new_reply[:8]:
            return True
    return False


# ── 回复多样性：动态禁用语 ──

def extract_banned_phrases(sid: str) -> list:
    """从最近回复中提取高频开头句式作为禁用语。"""
    from .state import recent_replies
    from .config import ANTI_REPEAT_BANNED_PHRASES

    history = list(recent_replies.get(sid, []))
    if len(history) < 2:
        return []

    openings = []
    for r in history[-6:]:
        r = r.strip()
        if len(r) >= 6:
            # 取前6-12个字符作为开头句式
            openings.append(r[:min(12, len(r))])

    if not openings:
        return []

    # 找出现次数 >= 2 的开头
    counter = Counter(openings)
    banned = [
        phrase for phrase, count in counter.most_common(ANTI_REPEAT_BANNED_PHRASES)
        if count >= 2
    ]
    return banned[:ANTI_REPEAT_BANNED_PHRASES]


def build_anti_repeat_hint(sid: str) -> str:
    """生成禁用语提示文本。"""
    banned = extract_banned_phrases(sid)
    if not banned:
        return ""

    phrases = "、".join(f'"{p}"' for p in banned)
    return f"本轮禁止使用这些开头/句式：{phrases}。换一种说法。"


def get_frequent_patterns(sid: str) -> list:
    """获取最近回复中的高频句式（供其他模块使用）。"""
    from .state import recent_replies
    history = list(recent_replies.get(sid, []))
    if len(history) < 3:
        return []

    patterns = []
    for r in history[-5:]:
        r = r.strip()
        if len(r) >= 8:
            patterns.append(r[:min(15, len(r))])

    counter = Counter(patterns)
    return [p for p, c in counter.most_common(3) if c >= 2]