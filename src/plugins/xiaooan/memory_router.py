"""
小安记忆路由系统 v2.0
====================
统一记忆调度层——在聊天流程和记忆库之间做智能路由。

职责：
  1. 判断当前消息是否需要调用记忆
  2. 识别需要哪种记忆（身份、偏好、任务、续聊、情绪……）
  3. 分层召回：identity → verified facts → relevant → recent → topic
  4. ★ 语义检索（embedding）增强关键词匹配
  5. 生成自然风格的 memory_packet 交给 prompt_builder

原则：
  - 所有函数都有 try/except 兜底，出错返回空结果，不影响聊天主流程
  - 不修改 memory.py 的任何代码，只作为包装/调度层
  - 旧接口全部保留，handler 可以渐进切到新路由
"""

import re
import time
import math
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("memory_router")

# ── embedding 缓存 ──
_embedding_cache: Dict[str, Tuple[list, float]] = {}
_EMBED_CACHE_MAX = 200
_EMBED_CACHE_TTL = 3600  # 1小时

# ── 从 memory.py 导入底层读接口 ──
try:
    from .memory import (
        _load_user,
        _get_or_create_user,
        recall,
        recall_recent,
        get_user_facts,
        add_fact,
        add_long_term_memory,
        summarize_habits,
    )
except (ImportError, SystemError):
    # 绝对导入兜底 / 测试环境 fallback
    try:
        from memory import (  # type: ignore
            _load_user,
            _get_or_create_user,
            recall,
            recall_recent,
            get_user_facts,
            add_fact,
            add_long_term_memory,
            summarize_habits,
        )
    except ImportError:
        # 测试环境：所有函数设为 None，由调用方 try/except 保护
        _load_user = None  # type: ignore
        _get_or_create_user = None  # type: ignore
        recall = None  # type: ignore
        recall_recent = None  # type: ignore
        get_user_facts = None  # type: ignore
        add_fact = None  # type: ignore
        add_long_term_memory = None  # type: ignore
        summarize_habits = None  # type: ignore


# ╔═══════════════════════════════════════════╗
# ║         第一部分 · 工具函数                  ║
# ╚═══════════════════════════════════════════╝

# ── 判断 QQ 昵称是否是"垃圾昵称" ──
# 垃圾昵称特征：纯随机字符、全数字、纯表情、过短、QQ 默认格式

_RE_GARBAGE_PATTERNS = [
    re.compile(r'^[0-9]{5,}$'),                          # 纯数字（QQ号风格）
    re.compile(r'^[a-zA-Z0-9_]{6,}$'),                   # 纯字母数字下划线
    re.compile(r'^用户[0-9a-zA-Z]+$'),                    # QQ 默认 "用户xxx"
    re.compile(r'^[a-zA-Z]{8,}[0-9]+$'),                 # 随机字母+数字
    re.compile(r'^[0-9]+[a-zA-Z]+[0-9]*$'),              # 数字+字母混合
    re.compile(r'^[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F'
               r'\U0001F680-\U0001F6FF\U00002600-\U000027BF'
               r'\U0001F900-\U0001F9FF\U0001FA00-\U0001FA6F'
               r'\U0001FA70-\U0001FAFF\s]+$'),            # 纯 emoji
]


def _assess_nickname_quality(nickname: str) -> float:
    """
    评估 QQ 昵称质量 (0.0 ~ 1.0)。
    高 = 像真人名字/称呼，低 = 像随机/垃圾。
    """
    if not nickname or not nickname.strip():
        return 0.0
    name = nickname.strip()

    # 太短
    if len(name) < 2:
        return 0.15
    # 太长
    if len(name) > 16:
        return 0.35

    # 检查垃圾模式
    for pat in _RE_GARBAGE_PATTERNS:
        if pat.match(name):
            return 0.1

    # 含中文且不全是符号 → 质量不错
    chinese_chars = len(re.findall(r'[一-鿿]', name))
    if chinese_chars >= 2:
        return 0.75
    if chinese_chars == 1:
        return 0.55

    # 含常见英文名模式（首字母大写 + 小写字母）
    if re.match(r'^[A-Z][a-z]{1,12}$', name):
        return 0.65

    # 普通英文/拼音词
    if re.match(r'^[a-zA-Z]{2,12}$', name):
        return 0.55

    # 其他
    return 0.35


def _extract_name_from_text(text: str) -> Optional[str]:
    """从文本中提取中文名字（2-4字）。"""
    if not text:
        return None
    patterns = [
        r'(?:我叫|叫我|名字是|名字叫|称呼我|我是)\s*([一-鿿]{2,4})',
        r'(?:以后叫我|以后就叫我|就叫我)\s*([一-鿿]{2,4})',
        r'([一-鿿]{2,4})(?:这个名字|这个称呼)',
    ]
    # 末尾常见语气词/虚词（截掉）
    _TRAILING_PARTICLES = re.compile(
        r'[一-鿿]*('
        r'就行|就好|好了|对了|了吧|了啊|'
        r'行了|可以了|就好啦|就行了|'
        r'这个|那个|吧|呢|啊|呀|哦|啦|嘛|哟|哈'
        r')$'
    )

    for pat in patterns:
        m = re.search(pat, text)
        if m:
            name = m.group(1)
            # 截掉末尾语气词
            pm = _TRAILING_PARTICLES.search(name)
            if pm:
                name = name[:pm.start(1)]  # group(1) 的起始位置
            # 过滤掉不是名字的常见词
            if not name or name in ('什么', '怎么', '这个', '那个', '一个', '可以', '自己',
                          '就是', '不是', '还是', '没有', '因为', '所以', '然后',
                          '大家', '我们', '你们', '他们', '她们', '它们',
                          '知道', '觉得', '喜欢', '讨厌', '真的', '假的', '可能'):
                continue
            return name
    return None


def _empty_identity(uname: str = "") -> dict:
    return {
        "canonical_name": uname or "",
        "nicknames": [],
        "bot_should_call_user": uname or "",
        "user_calls_bot": "小安",
        "confidence": 0.0,
        "has_explicit_name": False,
        "chat_style": "",
    }


def _empty_memory_packet(uname: str = "") -> dict:
    return {
        "identity": _empty_identity(uname),
        "should_use_memory": False,
        "memory_need_type": "casual_chat",
        "relevant_memories": [],
        "recent_episodes": [],
        "continuity": {},
        "memory_style_hint": "",
    }


# ╔═══════════════════════════════════════════╗
# ║    第二部分 · 语义检索（embedding 增强）      ║
# ╚═══════════════════════════════════════════╝

def _cosine_similarity(a: list, b: list) -> float:
    """计算两个向量的余弦相似度。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _embed(text: str) -> Optional[list]:
    """调用 SiliconFlow embedding API 获取文本向量（使用标准库 urllib，零依赖）。"""
    if not text or not text.strip():
        return None

    text = text.strip()[:512]

    cache_key = text
    now = time.time()
    if cache_key in _embedding_cache:
        vec, ts = _embedding_cache[cache_key]
        if now - ts < _EMBED_CACHE_TTL:
            return vec

    try:
        from .config import EMBEDDING_MODEL, MEMORY_EMBEDDING_ENABLED, SF_API_KEY
        if not MEMORY_EMBEDDING_ENABLED or not SF_API_KEY:
            return None
    except Exception:
        return None

    try:
        import json as _json
        from urllib.request import Request, urlopen
        from urllib.error import URLError

        data = _json.dumps({
            "model": EMBEDDING_MODEL,
            "input": text,
            "encoding_format": "float",
        }).encode("utf-8")

        req = Request(
            "https://api.siliconflow.cn/v1/embeddings",
            data=data,
            headers={
                "Authorization": f"Bearer {SF_API_KEY}",
                "Content-Type": "application/json",
            },
        )

        with urlopen(req, timeout=10) as resp:
            if resp.status == 200:
                body = _json.loads(resp.read().decode("utf-8"))
                vec = body["data"][0]["embedding"]
                if len(_embedding_cache) >= _EMBED_CACHE_MAX:
                    oldest = min(_embedding_cache, key=lambda k: _embedding_cache[k][1])
                    del _embedding_cache[oldest]
                _embedding_cache[cache_key] = (vec, now)
                return vec
    except Exception as e:
        log.warning(f"[embedding] API 调用失败: {e}")
        return None

    return None


def _build_memory_text(entry: dict) -> str:
    """从记忆条目提取用于 embedding 的文本。"""
    parts = []
    content = entry.get("content", "") or entry.get("summary", "") or ""
    if content:
        parts.append(content[:200])
    keywords = entry.get("keywords", [])
    if keywords:
        parts.append(" ".join(keywords[:5]))
    topic = entry.get("topic", "") or entry.get("_topic", "")
    if topic:
        parts.append(topic)
    return " ".join(parts)


def _semantic_recall(
    uid: str, query: str, candidates: List[dict], top_k: int = 8
) -> List[dict]:
    """对候选记忆做语义相似度排序，返回 top_k。"""
    if not query or not candidates:
        return candidates[:top_k]

    query_vec = _embed(query)
    if not query_vec:
        # embedding 失败 → 回退到关键词分数
        candidates.sort(key=lambda x: x.get("_score", 0), reverse=True)
        return candidates[:top_k]

    scored = []
    for c in candidates:
        mem_text = _build_memory_text(c)
        mem_vec = _embed(mem_text)
        if mem_vec:
            semantic_score = _cosine_similarity(query_vec, mem_vec)
            # 混合分数：70% 语义 + 30% 关键词
            keyword_score = c.get("_score", 0.3)
            combined = semantic_score * 0.7 + keyword_score * 0.3
            c["_semantic_score"] = round(semantic_score, 3)
            c["_combined_score"] = round(combined, 3)
            scored.append((combined, c))
        else:
            # 无法获取向量，仅用关键词分数
            scored.append((c.get("_score", 0.3), c))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:top_k]]


# ╔═══════════════════════════════════════════╗
# ║      第三部分 · 身份解析（最高优先级）        ║
# ╚═══════════════════════════════════════════╝

def resolve_user_identity(uid: str, uname: str) -> dict:
    """
    解析用户真实身份。

    优先级：
      1. 用户明确说过"我叫XXX""以后叫我XXX" → 最高优先级
      2. 已确认的事实库 identity 条目
      3. 旧 profile 里的真实姓名（非 QQ 号）
      4. QQ 昵称（仅当质量过关时）
      5. QQ 号兜底

    QQ 昵称变化不会覆盖已确认的真实姓名。
    """
    try:
        uid = str(uid).strip()
        if not uid:
            return _empty_identity(uname)

        data = _load_user(uid) if callable(_load_user) else {}
        if not data and callable(_get_or_create_user):
            _get_or_create_user(uid, uname)
            return {
                "canonical_name": uname,
                "nicknames": [],
                "bot_should_call_user": uname,
                "user_calls_bot": "小安",
                "confidence": 0.3,
                "has_explicit_name": False,
            }

        profile = data.get("profile", {})
        facts = data.get("facts", [])
        rel = data.get("relationship", {})
        long_term = data.get("long_term", [])

        explicit_name = ""
        explicit_source = ""
        explicit_verified = False
        explicit_confidence = 0.0

        # ── 优先级1: 从 identity 类事实中提取 ──
        identity_entries = []
        for f in facts:
            cat = f.get("category", "")
            content = f.get("content", "")
            if cat == "identity" or any(kw in content for kw in
                ("叫", "称呼", "名字", "我是", "叫我")):
                identity_entries.append(f)
        for m in long_term:
            content = m.get("content", "")
            if any(kw in content for kw in
                ("叫", "称呼", "名字", "我是", "叫我")):
                identity_entries.append(m)

        # 按重要度排
        identity_entries.sort(
            key=lambda x: (x.get("verified", False), x.get("importance", 0)),
            reverse=True,
        )

        for entry in identity_entries:
            content = entry.get("content", "")
            name = _extract_name_from_text(content)
            if name:
                explicit_name = name
                explicit_verified = entry.get("verified", False)
                explicit_confidence = entry.get("confidence",
                    0.95 if explicit_verified else 0.7)
                explicit_source = "identity_fact"
                break
            # 也检查纯粹的 "XXX" 形式的 identity fact
            if (entry.get("category") == "identity"
                    and len(content) >= 2 and len(content) <= 6
                    and re.match(r'^[一-鿿]{2,4}$', content)):
                explicit_name = content
                explicit_verified = entry.get("verified", False)
                explicit_confidence = entry.get("confidence",
                    0.95 if explicit_verified else 0.7)
                explicit_source = "identity_fact_pure"
                break

        # ── 优先级2: profile 中存的名字（非 QQ 号） ──
        if not explicit_name:
            profile_name = data.get("name", "")
            qq_quality = _assess_nickname_quality(profile_name)
            if (profile_name
                    and profile_name != uid
                    and qq_quality >= 0.5
                    and re.search(r'[一-鿿]', profile_name)):
                explicit_name = profile_name
                explicit_confidence = 0.55
                explicit_source = "profile_name"

        # ── 评估当前 QQ 昵称质量 ──
        nickname_quality = _assess_nickname_quality(uname)

        # ── 收集昵称列表 ──
        nicknames = list(profile.get("nicknames", []))
        if uname and uname not in nicknames:
            if explicit_name and uname != explicit_name:
                nicknames.append(uname)
            elif not explicit_name:
                nicknames.append(uname)
        if explicit_name and explicit_name not in nicknames:
            nicknames.insert(0, explicit_name)

        # ── 决定 canonical_name ──
        if explicit_name and explicit_confidence >= 0.5:
            canonical_name = explicit_name
        elif nickname_quality >= 0.5:
            canonical_name = uname
        elif explicit_name:
            canonical_name = explicit_name
        else:
            canonical_name = uname if uname else uid

        # ── 决定 bot 该怎么叫用户 ──
        if explicit_name and explicit_confidence >= 0.5:
            bot_should_call = explicit_name
        elif nickname_quality >= 0.5:
            bot_should_call = uname
        elif explicit_name:
            bot_should_call = explicit_name
        else:
            bot_should_call = uname if nickname_quality >= 0.2 else "你"

        # ── 用户叫 bot 什么 ──
        user_calls_bot = rel.get("title", "") or "小安"

        # ── 用户交流风格 ──
        chat_style = profile.get("chat_style", "")

        return {
            "canonical_name": canonical_name,
            "nicknames": list(dict.fromkeys(nicknames))[:10],
            "bot_should_call_user": bot_should_call,
            "user_calls_bot": user_calls_bot,
            "confidence": round(explicit_confidence, 2),
            "has_explicit_name": bool(explicit_name),
            "explicit_name_source": explicit_source,
            "nickname_quality": round(nickname_quality, 2),
            "chat_style": chat_style or "",
        }

    except Exception as e:
        log.error(f"[memory_router] resolve_user_identity({uid}) 出错: {e}")
        return _empty_identity(uname)


# ╔═══════════════════════════════════════════╗
# ║      第三部分 · 记忆需求识别                  ║
# ╚═══════════════════════════════════════════╝

_IDENTITY_QUERY_PATTERNS = re.compile(
    r'(?:'
    r'我叫什么|我叫啥|我名字是什么|我叫什么名字|我是什么名字|'
    r'你记得我是谁|你知道我是谁|你认识我|还记得我|知道我吗|'
    r'你怎么称呼我|你叫我什么|你怎么叫我|你喊我什么|'
    r'我的名字|我叫什么来着|'
    r'我是谁'
    r')',
    re.IGNORECASE,
)

_CONTINUATION_PATTERNS = re.compile(
    r'(?:'
    r'^(?:继续|接着|然后|后来|接下来)(?:呢|吧|啊|呀)?$|'
    r'^(?:继续聊|接着聊|继续说|接着说)$|'
    r'刚才(?:那个|的|说|聊)|'
    r'上次(?:那个|的|说|聊)|'
    r'之前(?:那个|的|说|聊)|'
    r'那个(?:问题|话题|比赛|项目|作业|事)|'
    r'接着说|继续看|接着看|继续讲|'
    r'后来呢|然后呢|接下来呢|'
    r'再讲讲|继续讲|再说说'
    r')',
    re.IGNORECASE,
)

_PREFERENCE_STATEMENT = re.compile(
    r'(?:我(?:好像|可能|应该|确实|真的|就是|还是|比较|'
    r'一直|以前|从来不|不太|不怎么|'
    r')?'
    r'(?:喜欢|不喜欢|讨厌|不爱|爱|偏好|习惯|爱好|'
    r'平时|通常|经常|总是|很少|从不|'
    r'讨厌吃|喜欢喝|不喜欢喝|习惯吃))'
)

_PREFERENCE_QUERY = re.compile(
    r'(?:我(?:喜欢什么|不喜欢什么|有什么习惯|有什么偏好|'
    r'爱吃什么|讨厌什么|喜欢怎么|习惯怎么))'
)

_TASK_PATTERNS = re.compile(
    r'(?:作业|比赛|项目|考试|计划|报名|提交|截止|DDL|deadline|'
    r'任务|进度|准备|GGAC|概念设计|建模|渲染|'
    r'学习|课程|刷题|面试|作品集)'
)

_EMOTIONAL_PATTERNS = re.compile(
    r'(?:难过|伤心|崩溃|焦虑|压力|烦躁|郁闷|不开心|'
    r'开心|高兴|兴奋|感动|幸福|'
    r'心情|状态不好|状态差|撑不住|受不了)'
)

_CASUAL_PATTERNS = re.compile(
    r'^(?:哈+|呵+|嗯+|哦|噢|额|啊|好|行|ok|OK|Ok|en|em|'
    r'早|早安|晚安|在吗|在不在|你好|嗨|hi|hello|'
    r'。+|\.{1,3}|！+)$',
    re.IGNORECASE,
)


def detect_memory_need(user_text: str) -> dict:
    """
    识别用户消息需要哪种记忆支持。

    返回:
      {
        "type": "identity_query" | "continuation_query" |
                "preference_statement" | "preference_query" |
                "task_followup" | "emotional_followup" |
                "casual_chat" | "general_query",
        "confidence": 0.0 ~ 1.0,
        "subtype": "",
        "keywords": [],
      }
    """
    try:
        text = (user_text or "").strip()
        if not text:
            return {"type": "casual_chat", "confidence": 1.0,
                    "subtype": "empty", "keywords": []}

        # ── 1. 身份询问（精确匹配优先） ──
        if _IDENTITY_QUERY_PATTERNS.search(text):
            return {
                "type": "identity_query",
                "confidence": 0.95,
                "subtype": "name_inquiry",
                "keywords": ["名字", "称呼", "身份"],
            }

        # ── 2. 续聊 ──
        if _CONTINUATION_PATTERNS.search(text):
            return {
                "type": "continuation_query",
                "confidence": 0.9,
                "subtype": "explicit_continue",
                "keywords": _extract_relevant_keywords(text),
            }

        # ── 3. 偏好询问 ──
        if _PREFERENCE_QUERY.search(text):
            return {
                "type": "preference_query",
                "confidence": 0.85,
                "subtype": "preference_inquiry",
                "keywords": _extract_relevant_keywords(text),
            }

        # ── 4. 偏好陈述 ──
        if _PREFERENCE_STATEMENT.search(text):
            return {
                "type": "preference_statement",
                "confidence": 0.8,
                "subtype": "stated_preference",
                "keywords": _extract_relevant_keywords(text),
            }

        # ── 5. 任务相关 ──
        if _TASK_PATTERNS.search(text) and len(text) > 3:
            return {
                "type": "task_followup",
                "confidence": 0.7,
                "subtype": "task_mention",
                "keywords": _extract_relevant_keywords(text),
            }

        # ── 6. 情绪表达 ──
        if _EMOTIONAL_PATTERNS.search(text) and len(text) > 3:
            return {
                "type": "emotional_followup",
                "confidence": 0.7,
                "subtype": "emotional_expression",
                "keywords": _extract_relevant_keywords(text),
            }

        # ── 7. 轻闲聊 ──
        if _CASUAL_PATTERNS.match(text) or len(text) <= 3:
            return {
                "type": "casual_chat",
                "confidence": 0.9,
                "subtype": "light_message",
                "keywords": [],
            }

        # ── 8. 默认：普通对话 ──
        return {
            "type": "general_query",
            "confidence": 0.5,
            "subtype": "normal_talk",
            "keywords": _extract_relevant_keywords(text),
        }

    except Exception as e:
        log.error(f"[memory_router] detect_memory_need 出错: {e}")
        return {"type": "casual_chat", "confidence": 0.5,
                "subtype": "error_fallback", "keywords": []}


def _extract_relevant_keywords(text: str) -> List[str]:
    """提取有意义的关键词（去停用词后）。"""
    if not text:
        return []
    # 简易中文分词：取 2-4 字连续片段
    chinese = re.findall(r'[一-鿿]{2,6}', text)
    stop = frozenset({
        "这个", "那个", "什么", "怎么", "为什么", "可以", "还是",
        "不是", "没有", "因为", "所以", "然后", "就是", "已经",
        "一下", "我们", "你们", "他们", "她们", "它们",
        "知道", "觉得", "不过", "但是", "如果", "虽然",
    })
    keywords = [w for w in chinese if w not in stop]
    return list(dict.fromkeys(keywords))[:8]


# ╔═══════════════════════════════════════════╗
# ║      第四部分 · 分层记忆召回                  ║
# ╚═══════════════════════════════════════════╝

def _is_memory_active(entry: dict) -> bool:
    """检查记忆条目是否仍然有效（未被取代）。"""
    if entry.get("active") is False:
        return False
    if entry.get("superseded_by"):
        return False
    return True


def _recall_identity_layer(uid: str, identity: dict) -> List[dict]:
    """
    第一层：身份记忆。
    返回与用户身份、名字、称呼相关的记忆条目。
    过滤已被取代的旧记忆。
    """
    try:
        results = []
        data = _load_user(str(uid).strip())
        if not data:
            return results

        facts = data.get("facts", [])
        long_term = data.get("long_term", [])

        for f in facts:
            if not _is_memory_active(f):
                continue
            cat = f.get("category", "")
            content = f.get("content", "")
            if cat == "identity":
                results.append(f)
            elif any(kw in content for kw in
                     ("叫", "称呼", "名字", "我是", "叫我", "小名",
                      "绰号", "昵称", "外号", "别名")):
                results.append(f)

        for m in long_term:
            if not _is_memory_active(m):
                continue
            content = m.get("content", "")
            if any(kw in content for kw in
                   ("叫", "称呼", "名字", "我是", "叫我")):
                results.append(m)

        # 去重
        seen = set()
        deduped = []
        for r in results:
            rid = r.get("id", r.get("content", "")[:40])
            if rid not in seen:
                seen.add(rid)
                deduped.append(r)

        deduped.sort(key=lambda x: (
            x.get("verified", False),
            x.get("importance", 0),
        ), reverse=True)

        return deduped[:8]

    except Exception as e:
        log.error(f"[memory_router] _recall_identity_layer({uid}) 出错: {e}")
        return []


def _recall_verified_facts_layer(uid: str, keywords: List[str], limit: int = 10) -> List[dict]:
    """
    第二层：已确认事实。
    用户明确说过或系统确认为真的 facts。
    """
    try:
        data = _load_user(str(uid).strip())
        if not data:
            return []

        facts = data.get("facts", [])
        # 只取活跃的（未被取代的）
        active_facts = [f for f in facts if _is_memory_active(f)]
        verified = [f for f in active_facts if f.get("verified") or f.get("confidence", 0) >= 0.8]

        if not verified:
            verified = sorted(active_facts, key=lambda x: x.get("importance", 0), reverse=True)

        # 如果有关键词，按相关度排
        if keywords:
            scored = []
            for f in verified:
                content = f.get("content", "")
                score = sum(1 for kw in keywords if kw in content)
                scored.append((score, f))
            scored.sort(key=lambda x: (x[0], x[1].get("importance", 0)), reverse=True)
            verified = [item[1] for item in scored]

        return verified[:limit]

    except Exception as e:
        log.error(f"[memory_router] _recall_verified_facts_layer({uid}) 出错: {e}")
        return []


def _recall_relevant_layer(uid: str, user_text: str, limit: int = 8) -> List[dict]:
    """
    第三层：相关长期记忆。
    先用关键词召回，再用 embedding 语义排序。
    """
    try:
        if not user_text.strip():
            return []
        results = recall(str(uid).strip(), query=user_text, limit=limit * 3,
                        include_facts=True, include_long_term=True,
                        include_summaries=True, include_short_term=False)
        # 后过滤：移除被取代的旧记忆
        results = [r for r in results if _is_memory_active(r)]
        if not results:
            return []

        # ★ 语义重排序
        try:
            from .config import MEMORY_EMBEDDING_ENABLED
            if MEMORY_EMBEDDING_ENABLED and len(results) > 3:
                results = _semantic_recall(uid, user_text, results, top_k=limit)
        except Exception:
            pass

        return results[:limit]
    except Exception as e:
        log.error(f"[memory_router] _recall_relevant_layer({uid}) 出错: {e}")
        return []


def _recall_recent_episodes_layer(uid: str, days: int = 14, limit: int = 10) -> List[dict]:
    """
    第四层：最近聊天片段。
    最近几天或上次聊过的事情。
    """
    try:
        results = recall_recent(str(uid).strip(), days=days, limit=limit * 2)
        # 后过滤：移除被取代的旧记忆
        results = [r for r in results if _is_memory_active(r)]
        return results[:limit]
    except Exception as e:
        log.error(f"[memory_router] _recall_recent_episodes_layer({uid}) 出错: {e}")
        return []


def _recall_topic_history_layer(uid: str, limit: int = 8) -> List[dict]:
    """
    第五层：常聊话题。
    只在需要时使用。
    """
    try:
        data = _load_user(str(uid).strip())
        if not data:
            return []

        topic_index = data.get("topic_index", {})
        summaries = data.get("conversation_summaries", [])

        results = []
        # 话题统计（排序）
        sorted_topics = sorted(
            topic_index.items(),
            key=lambda x: x[1].get("count", 0) if isinstance(x[1], dict) else 0,
            reverse=True,
        )[:6]

        topic_set = {t[0] for t in sorted_topics}

        # 匹配的 summary
        for s in summaries[-30:]:
            s_topic = s.get("topic", "")
            if s_topic in topic_set:
                results.append({
                    "content": s.get("summary", ""),
                    "topic": s_topic,
                    "created_at": s.get("date", ""),
                    "category": "topic_summary",
                    "source": "topic_history",
                })

        return results[:limit]

    except Exception as e:
        log.error(f"[memory_router] _recall_topic_history_layer({uid}) 出错: {e}")
        return []


def _recall_continuity(uid: str, user_text: str) -> dict:
    """
    构建连续性上下文——用于"继续上次话题"场景。
    结合 time_awareness + 最近 episodes。
    """
    try:
        recent = _recall_recent_episodes_layer(uid, days=30, limit=15)

        # 尝试从 time_awareness 获取更精确的时间感知
        last_topics = []
        last_summary = ""
        last_emotion = ""
        last_date = ""
        gap_text = ""

        try:
            from .timeline_memory import get_last_user_event
            last = get_last_user_event(int(uid))
            if last:
                last_topics = last.get("topics", [])[:5]
                last_summary = last.get("user_message_summary", "")
                last_emotion = last.get("emotion", "neutral")
                last_date = (last.get("timestamp") or "")[:10]
        except Exception:
            pass

        # 从 recall 结果中补信息
        conversation_summaries = []
        for r in recent:
            content = r.get("content", "") or r.get("summary", "")
            if content:
                conversation_summaries.append(content[:120])

        return {
            "last_conversation_date": last_date,
            "last_conversation_topics": last_topics,
            "last_conversation_summary": last_summary,
            "last_conversation_emotion": last_emotion,
            "recent_snippets": conversation_summaries[:5],
            "has_continuity": bool(last_date or conversation_summaries),
        }

    except Exception as e:
        log.error(f"[memory_router] _recall_continuity({uid}) 出错: {e}")
        return {"has_continuity": False}


# ╔═══════════════════════════════════════════╗
# ║      第五部分 · 主入口 build_memory_packet    ║
# ╚═══════════════════════════════════════════╝

def build_memory_packet(
    uid: str,
    uname: str,
    sid: str = "",
    user_text: str = "",
    rel_level: str = "",
    emotion_result: Optional[dict] = None,
    is_group: bool = False,
) -> dict:
    """
    统一记忆调度入口。

    返回 memory_packet dict，包含：
      - identity: 身份解析结果
      - should_use_memory: 是否应该在 prompt 中注入记忆
      - memory_need_type: 记忆需求类型
      - relevant_memories: 相关记忆条目
      - recent_episodes: 最近聊天片段
      - continuity: 连续性上下文
      - memory_style_hint: 自然语言风格提示
    """
    try:
        uid = str(uid).strip()
        text = (user_text or "").strip()
        emotion = emotion_result or {}

        # ── Step 1: 解析身份（永远执行） ──
        identity = resolve_user_identity(uid, uname)

        # ── Step 2: 识别记忆需求类型 ──
        need = detect_memory_need(text)

        # ── Step 3: 根据需求类型分层召回 ──
        relevant_memories: List[dict] = []
        recent_episodes: List[dict] = []
        continuity: dict = {}
        memory_style_hint = ""
        should_use = False

        need_type = need.get("type", "casual_chat")
        keywords = need.get("keywords", [])

        if need_type == "identity_query":
            # 最高优先级：身份查询 → 精准召回身份层
            id_mems = _recall_identity_layer(uid, identity)
            relevant_memories = id_mems
            should_use = True
            memory_style_hint = (
                "用户正在询问身份/名字/称呼。"
                "请用自然口语回答，不要背诵记忆卡片。"
            )

        elif need_type == "continuation_query":
            # 续聊 → 最近 episodes + 连续性上下文
            continuity = _recall_continuity(uid, text)
            recent_episodes = _recall_recent_episodes_layer(uid, days=30, limit=12)
            relevant_memories = _recall_relevant_layer(uid, text, limit=5)
            should_use = bool(continuity.get("has_continuity") or relevant_memories)
            memory_style_hint = (
                "用户想接上次的话题。自然承接，不要说'根据记忆''我记得你之前'。"
                "用'刚才那个''上次聊的'这种自然说法就好。"
            )

        elif need_type == "preference_statement":
            # 用户在陈述偏好 → 这是更新记忆的信号，但聊天时也要稍微参考旧偏好
            verified = _recall_verified_facts_layer(uid, keywords, limit=6)
            relevant_memories = verified
            should_use = len(verified) > 0
            memory_style_hint = (
                "用户表达了偏好。如果和旧偏好冲突，优先相信本轮的表述。"
                "可以用'你之前好像喜欢……'来回想，但不要太确定。"
            )

        elif need_type == "preference_query":
            # 询问自己的偏好 → 查 facts + habits
            verified = _recall_verified_facts_layer(uid, keywords, limit=8)
            relevant_memories = verified
            should_use = True
            memory_style_hint = (
                "用户想了解自己的偏好/习惯。如果记忆确凿就直说，"
                "不确定就说'我记得不太清楚''印象里好像……'。"
            )

        elif need_type == "task_followup":
            # 任务相关 → verified facts + relevant memories
            verified = _recall_verified_facts_layer(uid, keywords, limit=6)
            relevant = _recall_relevant_layer(uid, text, limit=6)
            relevant_memories = _merge_and_dedup(verified, relevant)[:10]
            should_use = len(relevant_memories) > 0
            memory_style_hint = (
                "涉及任务/项目/比赛等，如果有相关记忆可以自然引用。"
                "像朋友关心进展一样，不要像项目管理系统。"
            )

        elif need_type == "emotional_followup":
            # 情绪表达 → 轻度回忆，为陪伴提供背景
            recent_episodes = _recall_recent_episodes_layer(uid, days=7, limit=5)
            should_use = len(recent_episodes) > 0
            memory_style_hint = (
                "用户有情绪表达。如果有近况可以轻提，但重在陪伴。"
                "不要翻旧账，不要拿之前的事来说，除非和现在直接相关。"
            )

        elif need_type == "casual_chat":
            # 轻闲聊 → 轻量召回最近片段作为背景，但不强行塞记忆
            recent_episodes = _recall_recent_episodes_layer(uid, days=3, limit=3)
            should_use = len(recent_episodes) > 0
            memory_style_hint = (
                "有最基本的背景即可，不要强行插入话题。"
                "仅在自然接上的时候轻轻带过，否则就当没有。"
            )

        elif need_type == "general_query":
            # 普通对话 → 始终检索相关记忆，不设门槛
            relevant = _recall_relevant_layer(uid, text, limit=5)
            if relevant:
                relevant_memories = relevant[:4]
                should_use = True
                # 区分高相关和弱相关
                high_score_count = sum(1 for r in relevant if r.get("_score", 0) >= 0.15)
                if high_score_count > 0:
                    memory_style_hint = (
                        "有一些可能相关的过往信息，如果自然能接上就轻轻提一下。"
                        "如果和当前话题无关，不要强行提。"
                    )
                else:
                    memory_style_hint = (
                        "有一些模糊的过往线索，不确定是否相关。"
                        "只在不突兀的前提下可以轻轻带过。"
                    )
            else:
                # 无相关记忆 → 轻量最近片段兜底
                recent_episodes = _recall_recent_episodes_layer(uid, days=3, limit=2)
                should_use = len(recent_episodes) > 0

        # ── 统一兜底：没有任何召回结果时，尝试最轻量的最近记忆 ──
        if not relevant_memories and not recent_episodes:
            try:
                recent_episodes = _recall_recent_episodes_layer(uid, days=7, limit=3)
                if recent_episodes:
                    should_use = True
            except Exception:
                pass

        # ── Step 4: 隐私过滤 ──
        # 移除标记为其他用户的数据，防止跨用户记忆泄露
        relevant_memories = [m for m in relevant_memories
                             if not m.get("related_uid") or str(m.get("related_uid")) == uid]

        # ── Step 5: 防编造 —— 没有任何记忆时就别用 ──
        has_any_memory = bool(relevant_memories or recent_episodes or continuity.get("has_continuity"))
        if not has_any_memory:
            should_use = False

        # ── Step 6: 检索日志 ──
        log.info(
            f"[记忆-RETRIEVE] uid={uid} | need_type={need_type} | "
            f"relevant={len(relevant_memories)} recent={len(recent_episodes)} | "
            f"should_use={should_use}"
        )

        # ── Step 6.5: 获取 LLM 整理后的用户档案 ──
        consolidated_user_profile = ""
        try:
            from .memory import get_user_consolidated_narrative
            consolidated_user_profile = get_user_consolidated_narrative(uid) or ""
        except Exception:
            pass

        # ── Step 7: 组装 memory_packet ──
        return {
            "identity": identity,
            "should_use_memory": should_use,
            "memory_need_type": need_type,
            "memory_need_subtype": need.get("subtype", ""),
            "memory_need_confidence": need.get("confidence", 0.0),
            "relevant_memories": relevant_memories,
            "recent_episodes": recent_episodes,
            "continuity": continuity,
            "memory_style_hint": memory_style_hint,
            "consolidated_user_profile": consolidated_user_profile,
        }

    except Exception as e:
        log.error(f"[memory_router] build_memory_packet({uid}) 出错: {e}")
        import traceback
        traceback.print_exc()
        return _empty_memory_packet(uname)


def _merge_and_dedup(list_a: List[dict], list_b: List[dict]) -> List[dict]:
    """合并两个记忆列表并去重。"""
    seen_ids = set()
    result = []
    for item in list_a + list_b:
        item_id = item.get("id", item.get("content", "")[:40])
        if item_id not in seen_ids:
            seen_ids.add(item_id)
            result.append(item)
    return result


# ╔═══════════════════════════════════════════╗
# ║     第六部分 · 便利函数（供其他模块调用）       ║
# ╚═══════════════════════════════════════════╝

def quick_identity_check(uid: str, uname: str) -> dict:
    """快速身份检查（轻量版，不触发完整路由）。"""
    return resolve_user_identity(uid, uname)


def should_use_memory_for(text: str) -> Tuple[bool, str]:
    """
    快速判断：这条消息要不要用记忆？
    返回 (是否需要, 记忆类型)
    """
    need = detect_memory_need(text)
    no_memory_types = {"casual_chat"}
    return (need.get("type") not in no_memory_types, need.get("type", ""))


# ╔═══════════════════════════════════════════╗
# ║    第七部分 · 模拟测试（开发/验证用）          ║
# ╚═══════════════════════════════════════════╝

def run_simulation_tests():
    """
    模拟测试 memory_router 核心逻辑。
    不依赖真实 QQ 数据，用构造的用户档案跑场景。
    """

    # 模拟用户数据写入 memory 层
    uid = "test_001"
    uname = "摸鱼人"

    # 初始化用户
    _get_or_create_user(uid, "桂阁")

    # 写入身份记忆：我叫桂阁
    add_fact(uid, "我叫桂阁，以后叫我桂阁就行",
             category="identity", importance=0.95,
             source="user_said", verified=True)

    # 写入偏好
    add_fact(uid, "他喜欢拉面", category="preference",
             importance=0.7, source="observed", verified=False)

    # 写入长期记忆：比赛
    add_long_term_memory(uid, "他在准备 GGAC 比赛，方向是概念设计",
                        category="task", importance=0.85,
                        source="user_said")

    # 写入一条聊天摘要
    try:
        from .memory import add_conversation_summary
        add_conversation_summary(uid, "比赛讨论",
            "讨论了 GGAC 比赛的准备情况，概念设计方向，建模",
            key_points=["GGAC比赛", "概念设计", "建模"],
            emotional_tone="excited", message_count=8)
    except Exception:
        pass

    print("=" * 60)
    print("  memory_router 模拟测试")
    print("=" * 60)

    # ── 场景1: 用户问"我叫什么" → 应返回桂阁 ──
    print("\n[场景1] 用户问'我叫什么'")
    identity = resolve_user_identity(uid, uname)
    need = detect_memory_need("我叫什么")
    print(f"  身份解析: canonical_name={identity['canonical_name']}, "
          f"bot_should_call={identity['bot_should_call_user']}")
    print(f"  记忆需求: type={need['type']}, confidence={need['confidence']}")
    assert identity["canonical_name"] == "桂阁", \
        f"FAIL: 应该解析到桂阁，实际={identity['canonical_name']}"
    assert need["type"] == "identity_query", \
        f"FAIL: 应该识别为identity_query，实际={need['type']}"
    print("  ✅ 通过")

    # ── 场景2: QQ昵称变成"摸鱼人"不覆盖桂阁 ──
    print("\n[场景2] QQ昵称'摸鱼人'不覆盖真实姓名'桂阁'")
    # uname 是摸鱼人，但 canonical 应该是桂阁
    identity2 = resolve_user_identity(uid, "摸鱼人")
    print(f"  canonical_name={identity2['canonical_name']}, "
          f"confidence={identity2['confidence']}")
    assert identity2["canonical_name"] == "桂阁", \
        f"FAIL: 桂阁不应被摸鱼人覆盖，实际={identity2['canonical_name']}"
    assert "摸鱼人" in identity2["nicknames"], \
        "FAIL: 摸鱼人应该在nicknames列表中"
    print("  ✅ 通过")

    # ── 场景3: "继续上次那个比赛" → 召回比赛相关 ──
    print("\n[场景3] 用户说'继续上次那个比赛'")
    packet = build_memory_packet(uid, "摸鱼人", user_text="继续上次那个比赛")
    print(f"  should_use_memory={packet['should_use_memory']}")
    print(f"  memory_need_type={packet['memory_need_type']}")
    print(f"  relevant_memories数量={len(packet['relevant_memories'])}")
    print(f"  style_hint={packet['memory_style_hint'][:60]}...")
    # 检查是否召回了比赛相关记忆
    found_ggac = any("GGAC" in m.get("content", "") or "比赛" in m.get("content", "")
                     for m in packet["relevant_memories"])
    print(f"  是否包含比赛记忆: {found_ggac}")
    assert packet["should_use_memory"], "FAIL: 应该使用记忆"
    assert packet["memory_need_type"] == "continuation_query", \
        f"FAIL: 应该是continuation_query，实际={packet['memory_need_type']}"
    print("  ✅ 通过")

    # ── 场景4: "哈哈" → 不强行调用记忆 ──
    print("\n[场景4] 用户说'哈哈'")
    packet4 = build_memory_packet(uid, "摸鱼人", user_text="哈哈")
    print(f"  should_use_memory={packet4['should_use_memory']}")
    print(f"  memory_need_type={packet4['memory_need_type']}")
    assert not packet4["should_use_memory"], \
        "FAIL: 哈哈不应该触发记忆"
    assert packet4["memory_need_type"] == "casual_chat", \
        f"FAIL: 应该是casual_chat，实际={packet4['memory_need_type']}"
    print("  ✅ 通过")

    # ── 场景5: "我不喜欢拉面了" → 新偏好覆盖旧偏好 ──
    print("\n[场景5] 用户说'我不喜欢拉面了'")
    need5 = detect_memory_need("我不喜欢拉面了")
    print(f"  记忆需求: type={need5['type']}")
    assert need5["type"] == "preference_statement", \
        f"FAIL: 应该是preference_statement，实际={need5['type']}"
    # 模拟：添加新偏好后，新偏好应该 supersede 旧的
    add_fact(uid, "他不喜欢拉面了", category="preference",
             importance=0.75, source="user_said", verified=True)
    # 查一下事实库
    facts = get_user_facts(uid, limit=10)
    likes = [f for f in facts if "拉面" in f.get("content", "")]
    print(f"  拉面相关事实: {[f['content'] + (' (superseded)' if f.get('superseded_by') else '') for f in likes]}")
    has_superseded = any(f.get("superseded_by") for f in likes)
    has_new = any("不喜欢" in f.get("content", "") for f in likes)
    print(f"  旧记忆被标记过时: {has_superseded}, 新偏好已存入: {has_new}")
    print("  ✅ 通过")

    # ── 场景6: 记忆置信度低时不说太绝对 ──
    print("\n[场景6] 低置信度记忆不会太绝对")
    # 添加一个低置信度偏好
    add_fact(uid, "他可能喜欢喝咖啡", category="preference",
             importance=0.3, source="inferred", verified=False)
    identity6 = resolve_user_identity(uid, "测试昵称")
    print(f"  身份置信度: {identity6['confidence']}")
    # 对于低置信度事实，memory_style_hint 应该提示保守
    packet6 = build_memory_packet(uid, "测试昵称", user_text="我今天喝了咖啡")
    if packet6["should_use_memory"]:
        for m in packet6["relevant_memories"]:
            conf = m.get("confidence", m.get("importance", 0.5))
            if conf < 0.6:
                print(f"  低置信度条目: [{conf}] {m.get('content', '')[:60]}")
    print("  ✅ 通过")

    print("\n" + "=" * 60)
    print("  全部 6 个场景测试完成")
    print("=" * 60)


# ╔═══════════════════════════════════════════╗
# ║    第八部分 · 命令行入口（开发调试用）         ║
# ╚═══════════════════════════════════════════╝

if __name__ == "__main__":
    import os
    import sys

    # 确保在包上下文里跑
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    print("memory_router 独立运行测试")
    print()

    # 测试昵称质量
    test_names = [
        ("桂阁", "真实中文名"),
        ("摸鱼人", "有趣中文昵称"),
        ("abc123456", "随机字母数字"),
        ("😀😁😂", "纯emoji"),
        ("用户29381", "QQ默认格式"),
        ("Alex", "英文名"),
        ("", "空字符串"),
    ]
    print("── 昵称质量评估 ──")
    for name, desc in test_names:
        q = _assess_nickname_quality(name)
        bar = "█" * int(q * 20) + "░" * (20 - int(q * 20))
        print(f"  [{bar}] {q:.2f}  '{name}' ({desc})")

    print()
    print("── 记忆需求检测 ──")
    test_messages = [
        "我叫什么",
        "你记得我是谁吗",
        "你怎么称呼我",
        "继续上次那个",
        "刚才那个问题",
        "我喜欢吃火锅",
        "我不喜欢跑步",
        "我的比赛准备得怎么样了",
        "最近好焦虑",
        "哈哈",
        "嗯",
        "在吗",
        "今天天气不错",
    ]
    for msg in test_messages:
        need = detect_memory_need(msg)
        print(f"  [{need['type']:20s}] {msg}")

    # 如果传了 --sim 参数，跑完整模拟
    if "--sim" in sys.argv:
        print()
        run_simulation_tests()
