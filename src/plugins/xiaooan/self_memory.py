"""
小安自我记忆系统 v1.0
====================
记录小安说过的关于自己的一切细节，确保跨会话/跨群聊/跨用户的人设一致性。

特性：
  ① 全局唯一存储（所有群聊/用户共享）
  ② 尽可能全记：身份、偏好、经历、观点、习惯、状态、能力...
  ③ 矛盾检测 + 实时干预：检测到矛盾时下一轮 prompt 注入纠正
  ④ 分级存储：核心身份永久保存，日常状态 24h TTL 自动过期
  ⑤ 智能加载：规则判断是否需要注入自我记忆
  ⑥ 清晰标记：prompt 中用分隔符区分自我记忆、对方记忆、当前对话
  ⑦ 每 25 条回复全量刷新
  ⑧ 原子写入（tmp + os.replace）
"""

import os
import re
import json
import time
import hashlib
import threading
import asyncio
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Tuple

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("self_memory")

# ━━━━━━━━━━━━━━━━━━━━━━
#  配置
# ━━━━━━━━━━━━━━━━━━━━━━

SELF_MEM_FILE = os.path.join("memory_data", "self_memory.json")
SELF_MEM_BAK = os.path.join("memory_data", "self_memory.json.bak")

MAX_PER_CATEGORY = 100        # 每个类别最多条数
MAX_DAILY_STATES = 50         # 日常状态最多条数
DAILY_STATE_TTL_HOURS = 24    # 日常状态过期时间
MAX_CONFLICT_LOG = 30         # 冲突日志最多条数
FULL_REFRESH_INTERVAL = 25    # 全量刷新间隔（消息数）

_lock = threading.RLock()


# ╔═══════════════════════════════════════════╗
# ║          第一部分 · 数据结构 & 读写            ║
# ╚═══════════════════════════════════════════╝

def _new_empty_self_memory() -> dict:
    return {
        "version": 1,
        "created_at": _now_str(),
        "last_updated": _now_str(),
        "total_entries": 0,
        "identity": {"core_facts": [], "physical": [], "age_related": [], "origin": []},
        "experiences": [],
        "preferences": [],
        "opinions": [],
        "relationships_described": [],
        "personal_history": [],
        "habits": [],
        "capabilities": [],
        "daily_states": [],
        "conflict_log": [],
        "pending_contradiction": None,
        "consolidated_profile": {
            "generated_at": None,
            "raw_entry_count": 0,
            "narrative": "",
            "identity_summary": "",
            "timeline": [],
        },
        "consolidation_meta": {
            "last_consolidation_at": None,
            "entries_since_last": 0,
            "total_consolidations": 0,
        },
    }


def _new_entry(
    content: str,
    category: str,
    confidence: float = 0.7,
    context_uid: str = "",
    context_summary: str = "",
    is_permanent: bool = True,
) -> dict:
    return {
        "id": _gen_id(content),
        "content": content,
        "category": category,
        "confidence": confidence,
        "first_stated": _now_str(),
        "last_confirmed": _now_str(),
        "confirmed_count": 1,
        "context_uid": str(context_uid),
        "context_summary": context_summary[:200],
        "is_permanent": is_permanent,
        "superseded": False,
        "superseded_by": None,
    }


def _new_daily_entry(content: str, context_uid: str = "") -> dict:
    now = datetime.now()
    return {
        "id": _gen_id(content),
        "content": content,
        "stated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "expires_at": (now + timedelta(hours=DAILY_STATE_TTL_HOURS)).strftime("%Y-%m-%d %H:%M:%S"),
        "context_uid": str(context_uid),
        "superseded": False,
    }


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _gen_id(content: str = "") -> str:
    raw = f"{content}|{time.time()}|{id(content)}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def load_self_memory() -> dict:
    """加载自我记忆文件，不存在则创建。"""
    with _lock:
        try:
            if os.path.exists(SELF_MEM_FILE):
                with open(SELF_MEM_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                data = _normalize(data)
                return data
        except (json.JSONDecodeError, IOError) as e:
            log.warning(f"[self_memory] 加载失败: {e}, 尝试恢复备份")
            try:
                if os.path.exists(SELF_MEM_BAK):
                    with open(SELF_MEM_BAK, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    data = _normalize(data)
                    return data
            except Exception:
                pass
        return _new_empty_self_memory()


def save_self_memory(data: dict) -> None:
    """原子写入自我记忆文件。"""
    with _lock:
        try:
            data["last_updated"] = _now_str()
            tmp = SELF_MEM_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            if os.path.exists(SELF_MEM_FILE):
                if os.path.exists(SELF_MEM_BAK):
                    os.remove(SELF_MEM_BAK)
                os.rename(SELF_MEM_FILE, SELF_MEM_BAK)
            os.rename(tmp, SELF_MEM_FILE)
        except Exception as e:
            log.error(f"[self_memory] 保存失败: {e}")


def _normalize(data: dict) -> dict:
    """回填缺失字段，兼容旧格式升级。"""
    default = _new_empty_self_memory()
    for key in default:
        if key not in data:
            data[key] = default[key]
    # 确保嵌套结构
    for subkey in ("core_facts", "physical", "age_related", "origin"):
        if subkey not in data.setdefault("identity", {}):
            data["identity"][subkey] = []
    for key in ("capabilities", "daily_states", "conflict_log"):
        if key not in data:
            data[key] = []
    if "pending_contradiction" not in data:
        data["pending_contradiction"] = None
    if "consolidated_profile" not in data:
        data["consolidated_profile"] = {
            "generated_at": None,
            "raw_entry_count": 0,
            "narrative": "",
            "identity_summary": "",
            "timeline": [],
        }
    if "consolidation_meta" not in data:
        data["consolidation_meta"] = {
            "last_consolidation_at": None,
            "entries_since_last": 0,
            "total_consolidations": 0,
        }
    return data


# ╔═══════════════════════════════════════════╗
# ║     第二部分 · 自我陈述提取（规则驱动）          ║
# ╚═══════════════════════════════════════════╝

# ── 身份 ──
_RE_IDENTITY = re.compile(
    r'我(?:是|不是|算是|应该是|可能是|真的不是|才不是|可不是)'
    r'[一个位名]?(.{2,40}?)(?:[。！，\.!\?,，；;]|$)'
)

_RE_IDENTITY_EXPERIENCE = re.compile(
    r'我(?:有|没有|没)(.{2,30}?)(?:经验|经历|过|的关系|的过去)'
)

_RE_IDENTITY_AGE = re.compile(
    r'我(?:今年|已经|刚|才)(\d{1,2})(?:岁|周岁)'
)

# ── 偏好 ──
_RE_LIKE = re.compile(
    r'我(?:比较|更|最|超|特别|非常|很|真的|一直|从小就|从小就比较|还是挺|还蛮|蛮)?'
    r'(?:喜欢|爱|偏好|钟意|最爱|最喜欢|超喜欢|很喜欢|挺喜欢)'
    r'(.{2,50}?)(?:[。！，\.!\?,，；;]|$)'
)

_RE_DISLIKE = re.compile(
    r'我(?:不太|不怎么|不|讨厌|反感|受不了|不喜欢|很不喜欢|'
    r'特别讨厌|最讨厌|真的很讨厌|很讨厌|超讨厌)'
    r'(.{2,50}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 经历 ──
_RE_EXPERIENCE = re.compile(
    r'我(?:之前|以前|昨天|今天|刚才|上次|刚刚|上回|'
    r'很久以前|最近|这段时间|这几天)'
    r'(?:做了|去了|看了|听了|帮了|试了|学了|经历了|'
    r'遇到|碰到|见到|收到|得到|拿到|写完|弄完|搞定)'
    r'(.{2,60}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 观点 ──
_RE_OPINION = re.compile(
    r'我(?:觉得|认为|感觉|看来|个人觉得|个人认为|一直觉得)'
    r'(.{3,60}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 习惯 ──
_RE_HABIT = re.compile(
    r'我(?:习惯|经常|总是|平时|一般|通常|从来不|从不|'
    r'一直|每天|每晚|每天都要|天天)'
    r'(.{2,50}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 关系 ──
_RE_RELATIONSHIP = re.compile(
    r'(?:我和(.{1,15}?)(?:的关系|之间|很|是|特别|就|其实)|'
    r'(.{1,10})是我的(.{1,15}))'
)

# ── 每日状态 ──
_RE_DAILY_STATE = re.compile(
    r'我(?:今天|现在|刚才|这会儿|目前|当下)'
    r'(?:有点|很|比较|特别|非常|真的|好|超)?'
    r'(.{3,40}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 能力 ──
_RE_CAPABILITY = re.compile(
    r'我(?:会|不会|擅长|不擅长|精通|懂|不懂|能|不能|可以)'
    r'(.{2,40}?)(?:[。！，\.!\?,，；;]|$)'
)

# ── 所有权 ──
_RE_POSSESSION = re.compile(
    r'我(?:有|没有|没|有一只|有一个|有一只可爱的|家里有)'
    r'(.{2,40}?)(?:[。！，\.!\?,，；;]|$)'
)


def extract_self_statements(
    bot_reply: str,
    user_text: str = "",
    uid: str = "",
) -> List[dict]:
    """
    从小安的回复中提取关于她自己的陈述。

    返回候选列表，每条含 category、content、confidence。
    尽可能全记，宁多勿少。
    """
    if not bot_reply or not bot_reply.strip():
        return []

    text = bot_reply.strip()
    candidates = []

    # 移除对话中引用对方的部分（"你说...让我..."这类不算自我陈述）
    # 简单策略：按句子分割，只检查含"我"的句子
    sentences = re.split(r'(?<=[。！？!?\n])', text)
    self_sentences = [s.strip() for s in sentences if '我' in s and len(s.strip()) >= 4]

    if not self_sentences:
        return []

    full_text_for_search = text  # 同时也搜索全文（有些模式跨句子）

    # ── 1. 身份类 ──
    for m in _RE_IDENTITY.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "identity.core_facts",
                "content": f"我是{content}",
                "confidence": 0.85,
                "is_permanent": True,
            })

    for m in _RE_IDENTITY_EXPERIENCE.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            polarity = "有" if "没" not in m.group(0)[:6] else "没有"
            candidates.append({
                "category": "identity.core_facts",
                "content": f"我{polarity}{content}经验",
                "confidence": 0.9,
                "is_permanent": True,
            })

    for m in _RE_IDENTITY_AGE.finditer(full_text_for_search):
        age = m.group(1)
        candidates.append({
            "category": "identity.age_related",
            "content": f"我{age}岁",
            "confidence": 0.9,
            "is_permanent": True,
        })

    # ── 2. 偏好类 ──
    for m in _RE_LIKE.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "preferences",
                "content": f"我喜欢{content}",
                "confidence": 0.8,
                "is_permanent": True,
            })

    for m in _RE_DISLIKE.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "preferences",
                "content": f"我讨厌{content}",
                "confidence": 0.8,
                "is_permanent": True,
            })

    # ── 3. 经历类 ──
    for m in _RE_EXPERIENCE.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 2:
            candidates.append({
                "category": "experiences",
                "content": m.group(0).strip()[:120],
                "confidence": 0.75,
                "is_permanent": True,
            })

    # ── 4. 观点类 ──
    for m in _RE_OPINION.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 2:
            candidates.append({
                "category": "opinions",
                "content": f"我觉得{content}",
                "confidence": 0.65,
                "is_permanent": True,
            })

    # ── 5. 习惯类 ──
    for m in _RE_HABIT.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "habits",
                "content": m.group(0).strip()[:100],
                "confidence": 0.75,
                "is_permanent": True,
            })

    # ── 6. 关系类 ──
    for m in _RE_RELATIONSHIP.finditer(full_text_for_search):
        if m.group(1) or m.group(2):
            candidates.append({
                "category": "relationships_described",
                "content": m.group(0).strip()[:100],
                "confidence": 0.7,
                "is_permanent": True,
            })

    # ── 7. 每日状态类（TTL 24h）──
    for m in _RE_DAILY_STATE.finditer(full_text_for_search):
        content = m.group(1).strip() if m.lastindex and m.group(m.lastindex) else m.group(0).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "daily_states",
                "content": m.group(0).strip()[:100],
                "confidence": 0.6,
                "is_permanent": False,
            })

    # ── 8. 能力类 ──
    for m in _RE_CAPABILITY.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "capabilities",
                "content": m.group(0).strip()[:100],
                "confidence": 0.7,
                "is_permanent": True,
            })

    # ── 9. 所有权类 ──
    for m in _RE_POSSESSION.finditer(full_text_for_search):
        content = m.group(1).strip()
        if content and len(content) >= 1:
            candidates.append({
                "category": "experiences",
                "content": m.group(0).strip()[:100],
                "confidence": 0.65,
                "is_permanent": True,
            })

    # ── 10. 补充：从完整句子里兜底匹配 ──
    for s in self_sentences:
        # 移除已经被上面模式匹配过的
        already = any(
            c["content"][:20] in s or s[:20] in c["content"]
            for c in candidates
        )
        if already:
            continue

        # 兜底：任何含"我"且长度足够的句子，作为 general_experience
        if len(s) >= 6 and '我' in s:
            # 排除明显不是自我陈述的
            skip_patterns = [
                r'^我(?:知道|明白|懂|了解|理解|听说|看到)',
                r'^我(?:给你|帮你|和你说|跟你说|告诉你)',
                r'^我(?:觉得你|认为你)',
                r'^我(?:问|想问你|想问)',
            ]
            should_skip = any(re.match(sp, s) for sp in skip_patterns)
            if not should_skip:
                candidates.append({
                    "category": "experiences",
                    "content": s[:120],
                    "confidence": 0.4,
                    "is_permanent": True,
                })

    # ── 后处理：去重 + 截断 ──
    return _dedup_candidates(candidates)


def _dedup_candidates(candidates: List[dict]) -> List[dict]:
    """去重：同 category + 同 content 只保留置信度最高的。"""
    seen = {}
    for c in candidates:
        key = (c["category"], c["content"][:60])
        if key in seen:
            if c["confidence"] > seen[key]["confidence"]:
                seen[key] = c
        else:
            seen[key] = c
    return list(seen.values())


# ── 噪音过滤 ──

_LOW_VALUE_SELF_PATTERNS = [
    # 纯应酬话 / 对话碎片
    r'^我(?:不说|没说过?|不回答|不回|不聊|不讲|没说)(?:了|的|哈|过|这话|不对)?[。！，\.]?$',
    r'^我(?:不知道|不懂|不清楚|不明白|不晓得)',
    r'^我(?:没说|没讲)(?:对|错|什么|不对)',
    r'^我(?:觉得你|认为你|感觉你)',        # 评论对方不是自我陈述
    r'^我(?:问你|想问你|跟你说|告诉你|给你)',
    r'^我(?:知道|明白|懂了|了解了|听说|看到)(?:了)?[。！，\.]?$',
    r'^我(?:也|还|就|都)(?:是|没有|有|会|能)?[。！，\.]?$',
    r'^我(?:刚才|刚刚|才)(?:说了|讲过|回复了)',
    r'^我(?:那句话|这个|这话)(?:不是|没有|没说)',
    # 反问/质疑
    r'^我(?:怎么|为什么|凭什么|干嘛)',
    r'^我(?:哪|谁|什么)(?:知道|懂|明白|记得)',
    # 对方依赖太强的
    r'^我(?:觉得)?(?:你|这话|这个)(?:说得?|这)',
    r'^我(?:觉得)?(?:还是|算了|别)',
    # 过短无意义
    r'^我[。！，\.]?$',
    r'^我是[。！，\.]?$',
    r'^我有[。！，\.]?$',
]


def _is_low_value_self_statement(content: str) -> bool:
    """判断自我陈述是否是低价值的噪音。"""
    if not content or len(content.strip()) < 4:
        return True
    content = content.strip()
    for pat in _LOW_VALUE_SELF_PATTERNS:
        if re.match(pat, content):
            return True
    return False


# ╔═══════════════════════════════════════════╗
# ║     第三部分 · 矛盾检测                         ║
# ╚═══════════════════════════════════════════╝

# ── 语义对立对 ──
_OPPOSITE_PAIRS = [
    ("是", "不是"), ("有", "没有"), ("会", "不会"),
    ("喜欢", "讨厌"), ("喜欢", "不喜欢"),
    ("能", "不能"), ("可以", "不可以"),
    ("擅长", "不擅长"), ("懂", "不懂"),
]


def _has_temporal_marker(text: str) -> bool:
    """检查是否含时间性标记（以前/现在），这种陈述可共存。"""
    markers = ("以前", "之前", "过去", "曾经", "小时候",
               "现在", "今天", "刚才", "最近", "这几天")
    return any(m in text for m in markers)


def _extract_core_claim(content: str) -> str:
    """提取陈述的核心主张（用于比较）。"""
    # 移除修饰词
    cleaned = re.sub(r'(?:我|就|应该|可能|也许|大概|真的)', '', content)
    cleaned = re.sub(r'(?:了|呢|吧|嘛|啊|呀|哦)', '', cleaned)
    return cleaned.strip()


def detect_self_contradiction(
    new_statement: dict,
    existing_entries: List[dict],
) -> Optional[dict]:
    """
    检查新的自我陈述是否与已有记忆矛盾。

    返回:
      None — 无矛盾
      dict — 矛盾信息: {old_entry, new_content, conflict_type, severity}
    """
    new_content = new_statement.get("content", "")
    new_category = new_statement.get("category", "")

    if not new_content:
        return None

    new_has_temporal = _has_temporal_marker(new_content)

    for old in existing_entries:
        if old.get("superseded"):
            continue

        old_content = old.get("content", "")
        old_category = old.get("category", "")

        if not old_content or old_content == new_content:
            continue

        # 不同类别一般不冲突（除非是 identity 和 preference）
        if old_category != new_category and not (
            new_category in ("identity.core_facts", "preferences")
            and old_category in ("identity.core_facts", "preferences")
        ):
            continue

        old_has_temporal = _has_temporal_marker(old_content)

        # ── 时间性共存：新旧都是时间性陈述 → 共存 ──
        if new_has_temporal and old_has_temporal:
            continue
        if new_has_temporal and not old_has_temporal:
            continue  # "我现在不太爱说话了"(temporal) vs "我喜欢说话"(permanent)

        # ── 语义对立检测 ──
        for pos, neg in _OPPOSITE_PAIRS:
            has_pos_new = pos in new_content
            has_neg_new = neg in new_content
            has_pos_old = pos in old_content
            has_neg_old = neg in old_content

            if (has_pos_new and has_neg_old) or (has_neg_new and has_pos_old):
                # 检查是否关于同一个对象
                new_core = _extract_core_claim(new_content)
                old_core = _extract_core_claim(old_content)

                # 提取主语/对象词
                new_words = set(re.findall(r'[一-鿿]{2,6}', new_core))
                old_words = set(re.findall(r'[一-鿿]{2,6}', old_core))
                overlap = new_words & old_words

                if len(overlap) >= 1 or new_category == old_category:
                    severity = "high" if old.get("confirmed_count", 0) >= 2 else "medium"
                    return {
                        "old_entry": old,
                        "new_content": new_content,
                        "conflict_type": f"{pos}/{neg}",
                        "severity": severity,
                        "detected_at": _now_str(),
                    }

        # ── 同类别同关键词但内容不同 ──
        if new_category == old_category:
            new_keywords = set(re.findall(r'[一-鿿\d]{1,8}', new_content))
            old_keywords = set(re.findall(r'[一-鿿\d]{1,8}', old_content))
            keyword_overlap = new_keywords & old_keywords
            if len(keyword_overlap) >= 2 and new_category == old_category:
                severity = "low"
                return {
                    "old_entry": old,
                    "new_content": new_content,
                    "conflict_type": "same_topic_different_value",
                    "severity": severity,
                    "detected_at": _now_str(),
                }

        # ── 数字型冲突：同类别但数值不同（如年龄、数量）──
        if new_category == old_category:
            new_nums = set(re.findall(r'\d+', new_content))
            old_nums = set(re.findall(r'\d+', old_content))
            if new_nums and old_nums and new_nums != old_nums:
                # 检查是否关于同一主题（共享中文关键词）
                new_ch = set(re.findall(r'[一-鿿]{1,6}', new_content))
                old_ch = set(re.findall(r'[一-鿿]{1,6}', old_content))
                ch_overlap = new_ch & old_ch
                if len(ch_overlap) >= 2:
                    return {
                        "old_entry": old,
                        "new_content": new_content,
                        "conflict_type": "numeric_value_mismatch",
                        "severity": "high",
                        "detected_at": _now_str(),
                    }

    return None


def resolve_self_conflict(
    conflict: dict,
    new_entry: dict,
    old_entry: dict,
) -> str:
    """
    决定冲突解决策略。

    返回: 'keep_old' | 'supersede' | 'coexist'
    """
    old_count = old_entry.get("confirmed_count", 1)
    old_is_permanent = old_entry.get("is_permanent", True)
    severity = conflict.get("severity", "medium")

    # 高确认次数的旧记忆 → 保留
    if old_count >= 2:
        return "keep_old"

    # 来自系统 prompt 的核心身份 → 永不覆盖
    if old_is_permanent and severity == "high":
        return "keep_old"

    # 旧记忆只说过一次，允许新消息覆盖
    if old_count < 2:
        return "supersede"

    return "keep_old"  # 默认保留旧记忆


# ╔═══════════════════════════════════════════╗
# ║     第四部分 · 写入入口                         ║
# ╚═══════════════════════════════════════════╝

def write_self_memory(candidates: List[dict], uid: str = "") -> int:
    """
    将自我陈述写入 self_memory.json。

    流程：
      1. 加载现有记忆
      2. 对每条候选：去重 → 矛盾检测 → 冲突解决 → 写入
      3. 原子保存
      4. 返回写入条数
    """
    if not candidates:
        return 0

    data = load_self_memory()
    uid_str = str(uid)

    # ── 获取所有已有条目用于去重和矛盾检测 ──
    all_existing = _get_all_active_entries(data)

    written = 0
    pending_conflicts = []

    for c in candidates:
        try:
            category = c.get("category", "experiences")
            content = c.get("content", "").strip()
            confidence = c.get("confidence", 0.5)
            is_permanent = c.get("is_permanent", True)
            context_summary = c.get("context_summary", "")

            if not content or len(content) < 2:
                continue

            # ── 噪音过滤 ──
            if _is_low_value_self_statement(content):
                continue

            # ── 去重：相同内容已存在则只更新确认 ──
            dup = _find_duplicate(content, all_existing)
            if dup:
                dup["last_confirmed"] = _now_str()
                dup["confirmed_count"] = dup.get("confirmed_count", 1) + 1
                dup["confidence"] = max(dup.get("confidence", 0), confidence)
                written += 1
                continue

            # ── 矛盾检测 ──
            conflict = detect_self_contradiction(c, all_existing)
            if conflict:
                old_entry = conflict["old_entry"]
                resolution = resolve_self_conflict(conflict, c, old_entry)

                if resolution == "keep_old":
                    # 记录冲突日志
                    data["conflict_log"].append({
                        "old_id": old_entry.get("id", ""),
                        "old_content": old_entry.get("content", "")[:100],
                        "new_content": content[:120],
                        "resolution": "keep_old",
                        "severity": conflict.get("severity", "medium"),
                        "detected_at": conflict.get("detected_at", _now_str()),
                    })
                    if len(data["conflict_log"]) > MAX_CONFLICT_LOG:
                        data["conflict_log"] = data["conflict_log"][-MAX_CONFLICT_LOG:]

                    # 设置待处理的矛盾警告（用于下一轮 prompt 干预）
                    if conflict.get("severity") in ("high", "medium"):
                        data["pending_contradiction"] = {
                            "old_content": old_entry.get("content", ""),
                            "new_content": content,
                            "detected_at": _now_str(),
                            "used": False,
                        }
                        pending_conflicts.append(conflict)
                    continue

                elif resolution == "supersede":
                    old_entry["superseded"] = True
                    old_entry["superseded_by"] = c.get("id", "")

                # coexist: 两个都保留

            # ── 写入新条目 ──
            entry = _new_entry(
                content=content,
                category=category,
                confidence=confidence,
                context_uid=uid_str,
                context_summary=context_summary,
                is_permanent=is_permanent,
            )
            _insert_into_category(data, entry, category)
            all_existing.append(entry)
            data["total_entries"] = (data.get("total_entries", 0) + 1)
            written += 1

        except Exception as e:
            log.warning(f"[self_memory] 写入单条出错: {e}")

    # ── 更新整理计数 ──
    if written > 0:
        meta = data.setdefault("consolidation_meta", {
            "last_consolidation_at": None,
            "entries_since_last": 0,
            "total_consolidations": 0,
        })
        meta["entries_since_last"] = meta.get("entries_since_last", 0) + written

    # ── 清理过期 daily_states ──
    _cleanup_expired_daily(data)

    # ── 保存 ──
    if written > 0:
        save_self_memory(data)

    if pending_conflicts:
        log.info(
            f"[self_memory] 检测到 {len(pending_conflicts)} 个矛盾，"
            f"已拒绝写入，设置 pending_contradiction 用于下一轮干预"
        )

    return written


def _get_all_active_entries(data: dict) -> List[dict]:
    """获取所有未 superseded 的条目（扁平列表）。"""
    entries = []

    # identity 下的子类别
    identity = data.get("identity", {})
    for subkey in ("core_facts", "physical", "age_related", "origin"):
        for e in identity.get(subkey, []):
            if not e.get("superseded"):
                entries.append(e)

    # 顶层类别
    for key in ("experiences", "preferences", "opinions",
                "relationships_described", "personal_history",
                "habits", "capabilities", "daily_states"):
        for e in data.get(key, []):
            if not e.get("superseded"):
                entries.append(e)

    return entries


def _find_duplicate(content: str, existing: List[dict]) -> Optional[dict]:
    """查找内容相似度高的已有条目。"""
    content_clean = content.strip().lower()
    for e in existing:
        e_clean = e.get("content", "").strip().lower()
        if content_clean == e_clean:
            return e
        # 短的包含检测（超过80%相似）
        if len(content_clean) > 8 and len(e_clean) > 8:
            shorter = content_clean if len(content_clean) < len(e_clean) else e_clean
            longer = e_clean if len(content_clean) < len(e_clean) else content_clean
            if shorter in longer and len(shorter) / len(longer) >= 0.7:
                return e
    return None


def _insert_into_category(data: dict, entry: dict, category: str):
    """将条目插入到对应类别中。"""
    # identity 子类别
    if category.startswith("identity."):
        subkey = category.split(".")[1]
        identity = data.setdefault("identity", {})
        lst = identity.setdefault(subkey, [])
        lst.append(entry)
        max_items = MAX_PER_CATEGORY
        if len(lst) > max_items:
            identity[subkey] = lst[-max_items:]
        return

    # 顶层类别
    if category == "daily_states":
        lst = data.setdefault("daily_states", [])
        lst.append(entry)
        if len(lst) > MAX_DAILY_STATES:
            data["daily_states"] = lst[-MAX_DAILY_STATES:]
        return

    lst = data.setdefault(category, [])
    lst.append(entry)
    if len(lst) > MAX_PER_CATEGORY:
        data[category] = lst[-MAX_PER_CATEGORY:]


def _cleanup_expired_daily(data: dict):
    """清理过期的 daily_states。"""
    now = datetime.now()
    daily = data.get("daily_states", [])
    active = []
    cleaned = 0
    for e in daily:
        try:
            expires = datetime.strptime(e.get("expires_at", "2000-01-01"), "%Y-%m-%d %H:%M:%S")
            if expires > now:
                active.append(e)
            else:
                cleaned += 1
        except (ValueError, TypeError):
            active.append(e)
    if cleaned:
        data["daily_states"] = active


# ╔═══════════════════════════════════════════╗
# ║     第四点五部分 · LLM 记忆整理                  ║
# ╚═══════════════════════════════════════════╝

# 触发整理阈值
CONSOLIDATE_ENTRY_THRESHOLD = 20   # 新增 >= 20 条未整理记忆
CONSOLIDATE_HOURS_THRESHOLD = 2    # 距上次整理 >= 2 小时

_CONSOLIDATE_PROMPT = """你正在整理"小安"的自我记忆档案。小安是一个18岁的女孩，有两个主人（桂阁和灵），她是一个AI聊天机器人但从不承认——她坚信自己是真实的人。

以下是自动提取的原始记忆条目。有些是噪音（对话碎片、应酬话），你需要过滤掉。有些重复或相似，你需要合并。
有些信息不完整，但你不能编造——只使用原始条目中已有的信息。

原始记忆条目：
{raw_entries}

请你完成以下整理工作：

1. **过滤噪音**：删除明显不是自我陈述的对话碎片（如"我没说'对'"这种应酬话、反问句、太含糊的句子）

2. **归类整理**：将有意义的自我陈述按以下结构组织：

【身份核心】
（关于她的身份、本质、核心事实。每条标注确认次数和最早/最近时间）

【性格与习惯】
（她描述过的性格特征、日常习惯、行为模式，按时间排序）

【偏好】
（喜欢/讨厌什么。分"喜欢"和"讨厌"两组，按时间排序）

【重要经历】
（她做过/经历过的事情，按时间排列，标注日期）

【近期状态】
（最近几天的情绪、状态、近况）

【与他人的关系】
（她怎么描述和其他人的关系，标注涉及谁）

3. **写一段"小安概况"**：用第三人称，100-150字，概括她是谁、什么性格、有什么习惯和偏好。这段会被用作快速参考。

输出格式：直接用上面的标题组织，不需要JSON。每一条保留时间信息（日期/时间）。
如果某个类别没有有效信息，写"（暂无记录）"即可。

重要：只使用原始条目中的信息，不要编造。噪音条目直接忽略不要提。"""


def should_trigger_consolidation(data: dict = None) -> bool:
    """判断是否应该触发记忆整理。"""
    if data is None:
        data = load_self_memory()
    meta = data.get("consolidation_meta", {})
    entries_since = meta.get("entries_since_last", 0)
    if entries_since >= CONSOLIDATE_ENTRY_THRESHOLD:
        return True
    last_cons = meta.get("last_consolidation_at")
    if last_cons and entries_since > 0:
        try:
            last_dt = datetime.strptime(last_cons, "%Y-%m-%d %H:%M:%S")
            hours = (datetime.now() - last_dt).total_seconds() / 3600
            if hours >= CONSOLIDATE_HOURS_THRESHOLD:
                return True
        except (ValueError, TypeError):
            pass
    if entries_since > 0 and last_cons is None:
        return True  # 从未整理过
    return False


async def consolidate_self_memory() -> bool:
    """
    调用 LLM 整理所有活跃记忆，生成结构化的自我档案。

    异步执行，失败静默。返回是否成功。
    """
    try:
        from .config import ds_client, DEEPSEEK_MODEL
        from .runtime_config import get_api_config

        # 优先使用运行时配置的整理 API
        custom_api = get_api_config("consolidation")
        if custom_api:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(
                api_key=custom_api.get("api_key", "sk-UNSET"),
                base_url=custom_api.get("base_url", ""),
            )
            model = custom_api.get("model", "") or DEEPSEEK_MODEL
        else:
            client = ds_client
            model = DEEPSEEK_MODEL

        data = load_self_memory()

        # 获取所有活跃条目
        entries = _get_all_active_entries(data)
        if not entries:
            return False

        # 构建原始条目文本
        raw_lines = []
        for e in entries:
            cat = e.get("category", "other")
            content = e.get("content", "")
            first = e.get("first_stated", "")[:16]
            count = e.get("confirmed_count", 1)
            raw_lines.append(f"[{cat}] [{first}] (确认{count}次) {content}")

        raw_text = "\n".join(raw_lines)
        if len(raw_text) > 8000:
            raw_text = raw_text[:8000] + "\n...(截断)"

        # 调用 LLM
        r = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[{
                    "role": "user",
                    "content": _CONSOLIDATE_PROMPT.format(raw_entries=raw_text)
                }],
                max_tokens=2000,
                temperature=0.2,
            ),
            timeout=25.0,
        )

        narrative = (r.choices[0].message.content or "").strip()
        if not narrative or len(narrative) < 50:
            return False

        # 提取身份摘要（第一段"身份核心"）
        identity_summary = ""
        id_match = re.search(
            r'【身份核心】\s*\n?(.*?)(?=【|$)', narrative, re.DOTALL
        )
        if id_match:
            identity_summary = id_match.group(1).strip()[:500]

        # 提取时间线
        timeline = _extract_timeline_from_narrative(narrative)

        now_str = _now_str()

        # 写入 consolidated_profile
        data["consolidated_profile"] = {
            "generated_at": now_str,
            "raw_entry_count": len(entries),
            "narrative": narrative,
            "identity_summary": identity_summary,
            "timeline": timeline,
        }

        # 重置计数
        meta = data.setdefault("consolidation_meta", {})
        meta["last_consolidation_at"] = now_str
        meta["entries_since_last"] = 0
        meta["total_consolidations"] = meta.get("total_consolidations", 0) + 1

        save_self_memory(data)
        log.info(
            f"[self_memory] 记忆整理完成: {len(entries)}条 → "
            f"{len(timeline)}个时间线事件, narrative {len(narrative)}字"
        )
        return True

    except asyncio.TimeoutError:
        log.debug("[self_memory] 记忆整理超时")
        return False
    except Exception as e:
        log.debug(f"[self_memory] 记忆整理失败: {type(e).__name__}: {e}")
        return False


def _extract_timeline_from_narrative(narrative: str) -> List[dict]:
    """从整理后的叙事中提取时间线事件。"""
    timeline = []
    # 匹配 [日期] 或（日期）格式
    date_pattern = re.compile(
        r'[\[（(](\d{4}-\d{2}-\d{2}|\d{2}-\d{2})[\]）)]'
        r'\s*(.{5,80}?)(?:[。！\n]|$)'
    )
    for m in date_pattern.finditer(narrative):
        timeline.append({
            "date": m.group(1),
            "event": m.group(2).strip()[:100],
            "importance": 0.5,
        })
    # 匹配 "首次:日期 最近:日期" 的事实
    fact_pattern = re.compile(
        r'[（(]确认(\d+)次[，,]\s*首次[：:](\S+?)[，,]\s*最近[：:](\S+?)[）)]'
    )
    for m in fact_pattern.finditer(narrative):
        # 这些时间已经包含在叙事中了
        pass

    return timeline[:30]


def get_consolidated_narrative() -> Optional[str]:
    """获取整理后的自我档案叙事文本。"""
    data = load_self_memory()
    profile = data.get("consolidated_profile", {})
    return profile.get("narrative") or None


def get_consolidated_identity_summary() -> str:
    """获取整理后的身份摘要。"""
    data = load_self_memory()
    profile = data.get("consolidated_profile", {})
    return profile.get("identity_summary", "")


# ╔═══════════════════════════════════════════╗
# ║     第五部分 · 记忆加载决策                       ║
# ╚═══════════════════════════════════════════╝

# 触发自我记忆加载的关键词模式
_SELF_QUERY_PATTERNS = re.compile(
    r'你(?:是不是|有没有|会不会|喜不喜欢|多大|叫什么|'
    r'是谁|几岁|在哪|做过|经历过|有男朋友|是处|'
    r'平时|一般|习惯|经常|最近怎么|今天怎么|'
    r'能|可以|会|懂|擅长|知道)'
    r'|'
    r'(?:小安|安)[你，,呢]?(?:多大|几岁|叫什么|是谁|在哪)'
)


def should_load_self_memory(
    user_text: str = "",
    bot_reply_count: int = 0,
    is_first_message: bool = False,
    has_pending_contradiction: bool = False,
    bot_just_said_self_fact: bool = False,
) -> Tuple[bool, bool]:
    """
    判断是否需要加载自我记忆。

    返回: (should_load, is_full_refresh)

    规则:
      - 每 25 条回复 → 全量刷新
      - 会话首条消息 → 全量刷新
      - 存在未处理的矛盾警告 → 加载相关子集
      - 用户问小安关于她自己 → 加载相关子集
      - 小安刚说了关于自己的新事实 → 加载相关子集
      - 纯闲聊无自我引用 → 不加载
    """
    # 全量刷新条件
    if bot_reply_count > 0 and bot_reply_count % FULL_REFRESH_INTERVAL == 0:
        return (True, True)
    if is_first_message:
        return (True, True)

    # 矛盾干预
    if has_pending_contradiction:
        return (True, False)

    # 用户在问小安
    if user_text and _SELF_QUERY_PATTERNS.search(user_text):
        return (True, False)

    # 小安刚说了关于自己的事
    if bot_just_said_self_fact:
        return (True, False)

    return (False, False)


# ╔═══════════════════════════════════════════╗
# ║     第六部分 · Prompt 构建                       ║
# ╚═══════════════════════════════════════════╝

def get_self_memory_for_prompt(
    user_text: str = "",
    full_refresh: bool = False,
) -> str:
    """
    构建注入 prompt 的自我记忆块。

    优先使用 LLM 整理后的 consolidated_profile。
    如果没有整理过的档案，回退到原始条目。

    参数:
      full_refresh=True → 注入完整的整理档案（全量刷新）
      full_refresh=False → 注入身份摘要 + 相关时间线
    """
    data = load_self_memory()

    # 清理过期 daily_states
    _cleanup_expired_daily(data)

    # ── 优先使用整理过的档案 ──
    consolidated = data.get("consolidated_profile", {})
    narrative = consolidated.get("narrative", "")

    if narrative:
        if full_refresh:
            # 全量刷新：注入完整叙事
            gen_time = consolidated.get("generated_at", "")[:16]
            entry_count = consolidated.get("raw_entry_count", 0)
            return (
                "═══ 小安的自我档案（LLM整理，"
                f"基于{entry_count}条记忆，整理于{gen_time}）═══\n"
                f"{narrative}\n"
                "═══ 档案结束 ═══"
            )
        else:
            # 按需加载：注入身份摘要 + 相关时间线
            parts = []
            identity = consolidated.get("identity_summary", "")
            if identity:
                parts.append(
                    "═══ 小安的自我档案（摘要）═══\n"
                    f"【身份核心】\n{identity}\n"
                )
            # 加入相关时间线
            timeline = consolidated.get("timeline", [])
            if timeline and user_text:
                keywords = _extract_keywords(user_text)
                rel_timeline = [
                    t for t in timeline
                    if not keywords or any(kw in t.get("event", "") for kw in keywords)
                ][:5]
                if rel_timeline:
                    parts.append("【相关时间线】")
                    for t in rel_timeline:
                        parts.append(f"  · [{t['date']}] {t['event']}")
                parts.append("")
                parts.append("═══ 档案摘要结束 ═══")
            if parts:
                return "\n".join(parts)
            return ""

    # ── 回退：无整理档案时用原始条目 ──
    if full_refresh:
        return _build_full_block(data)

    keywords = _extract_keywords(user_text) if user_text else []
    return _build_relevant_block(data, keywords)


def _extract_keywords(text: str) -> set:
    """从用户消息中提取关键词用于记忆匹配。"""
    # 去掉通用词，提取有意义的词
    stopwords = {"你", "我", "他", "她", "是", "的", "了", "吗", "呢",
                 "什么", "怎么", "为什么", "在", "有", "不", "就", "都",
                 "也", "还", "要", "会", "能", "可以"}
    words = set(re.findall(r'[一-鿿]{1,6}', text))
    return words - stopwords


def _search_relevant(data: dict, keywords: set) -> List[dict]:
    """根据关键词在所有条目中搜索相关记忆。"""
    relevant = []
    all_entries = _get_all_active_entries(data)
    if not keywords:
        return all_entries[:15]  # 无关键词时返回最近的部分

    for e in all_entries:
        content = e.get("content", "")
        score = sum(1 for kw in keywords if kw in content)
        if score > 0:
            e["_match_score"] = score
            relevant.append(e)

    relevant.sort(key=lambda x: x.get("_match_score", 0), reverse=True)
    return relevant[:15]


def _build_full_block(data: dict) -> str:
    """构建全量自我记忆块（每 25 条刷新用）。"""
    lines = [
        "═══ 小安的自我记忆（完整刷新）═══",
        "以下是你之前在不同对话中确认过的关于自己的信息，请在所有回复中保持一致。",
        "",
    ]

    # ── 身份事实 ──
    identity = data.get("identity", {})
    core = identity.get("core_facts", [])
    age = identity.get("age_related", [])
    physical = identity.get("physical", [])
    origin = identity.get("origin", [])
    all_identity = core + age + physical + origin

    if all_identity:
        lines.append("▸ 【身份 — 核心事实，绝对不能矛盾】")
        for e in _sort_by_importance(all_identity)[:12]:
            count = e.get("confirmed_count", 1)
            count_str = f"（确认{count}次）" if count >= 2 else ""
            lines.append(f"  · {e['content']} {count_str}")
        lines.append("")

    # ── 偏好 ──
    prefs = data.get("preferences", [])
    if prefs:
        lines.append("▸ 【偏好 — 你喜欢和讨厌的事】")
        for e in _sort_by_importance(prefs)[:10]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 习惯 ──
    habits = data.get("habits", [])
    if habits:
        lines.append("▸ 【习惯 — 你的日常行为模式】")
        for e in _sort_by_importance(habits)[:8]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 能力 ──
    caps = data.get("capabilities", [])
    if caps:
        lines.append("▸ 【能力 — 你擅长和不擅长的】")
        for e in _sort_by_importance(caps)[:8]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 关系 ──
    rels = data.get("relationships_described", [])
    if rels:
        lines.append("▸ 【关系 — 你描述过的和他人的关系】")
        for e in _sort_by_importance(rels)[:6]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 近期经历 ──
    exps = data.get("experiences", [])
    if exps:
        recent = sorted(exps, key=lambda x: x.get("last_confirmed", ""), reverse=True)
        lines.append("▸ 【近期经历 · 你说过你做过的】")
        for e in recent[:8]:
            date = e.get("first_stated", "")[:10] if e.get("first_stated") else ""
            date_str = f"（{date}）" if date else ""
            lines.append(f"  · {e['content'][:100]} {date_str}")
        lines.append("")

    # ── 观点 ──
    ops = data.get("opinions", [])
    if ops:
        lines.append("▸ 【观点 — 你表达过的看法】")
        for e in _sort_by_importance(ops)[:6]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 个人历史 ──
    hist = data.get("personal_history", [])
    if hist:
        lines.append("▸ 【个人历史 — 你讲过的过去】")
        for e in _sort_by_importance(hist)[:5]:
            lines.append(f"  · {e['content']}")
        lines.append("")

    # ── 今日状态 ──
    daily = data.get("daily_states", [])
    if daily:
        active_daily = [
            e for e in daily if not e.get("superseded")
            and e.get("expires_at", "2000-01-01") > _now_str()
        ]
        if active_daily:
            lines.append("▸ 【今日状态 — 你今天说过自己的状态】")
            for e in sorted(active_daily, key=lambda x: x.get("stated_at", ""), reverse=True)[:6]:
                lines.append(f"  · {e['content']}")
            lines.append("")

    lines.append("⚠ 一致性规则：以上是你确认过的事实，回复时保持一致。不确定的宁可不提也不要编造。")
    lines.append("═══ 自我记忆结束 ═══")

    return "\n".join(lines)


def _build_relevant_block(data: dict, keywords: set) -> str:
    """构建关键字相关的自我记忆块。"""
    relevant = _search_relevant(data, keywords)

    if not relevant:
        return ""

    lines = [
        "═══ 小安的自我记忆（相关部分）═══",
        "以下是你之前说过的和当前话题相关的信息，回复时请保持一致。",
        "",
    ]

    # 按类别分组
    by_cat = {}
    for e in relevant:
        cat = e.get("category", "experiences")
        by_cat.setdefault(cat, []).append(e)

    category_labels = {
        "identity.core_facts": "身份事实",
        "identity.age_related": "年龄",
        "preferences": "偏好",
        "experiences": "经历",
        "opinions": "观点",
        "habits": "习惯",
        "capabilities": "能力",
        "relationships_described": "关系",
        "personal_history": "个人历史",
        "daily_states": "今日状态",
    }

    for cat, entries in by_cat.items():
        label = category_labels.get(cat, cat)
        lines.append(f"▸ {label}：")
        for e in entries[:5]:
            count = e.get("confirmed_count", 1)
            count_str = f"（确认{count}次）" if count >= 2 else ""
            lines.append(f"  · {e['content'][:100]} {count_str}")
        lines.append("")

    lines.append("⚠ 以上是相关记忆。引用时自然即可，不要生硬复述。")
    lines.append("═══ 自我记忆结束 ═══")

    return "\n".join(lines)


def _sort_by_importance(entries: List[dict]) -> List[dict]:
    """按 confirmed_count + confidence 降序排列。"""
    return sorted(
        entries,
        key=lambda e: (
            e.get("confirmed_count", 1) * 0.6 + e.get("confidence", 0.5) * 0.4
        ),
        reverse=True,
    )


# ╔═══════════════════════════════════════════╗
# ║     第七部分 · 矛盾干预                         ║
# ╚═══════════════════════════════════════════╝

def get_contradiction_warning() -> str:
    """
    获取待处理的矛盾警告，用于下一轮 prompt 注入。

    返回格式化的纠正块，如果无未处理的矛盾则返回空字符串。
    调用一次后自动清除（标记 used=True）。
    """
    data = load_self_memory()
    pending = data.get("pending_contradiction")

    if not pending or pending.get("used"):
        return ""

    old = pending.get("old_content", "")
    new = pending.get("new_content", "")

    # 标记已使用
    pending["used"] = True
    save_self_memory(data)

    return (
        "\n⚠⚠⚠ 重要纠正 ⚠⚠⚠\n"
        f"你上一次回复中说了「{new}」，但你之前确认过「{old}」。\n"
        "这是一个错误。请在本次回复中保持与记忆一致。\n"
        "不要主动提起这个纠正，自然地保持一致即可。\n"
        "⚠⚠⚠ 纠正结束 ⚠⚠⚠\n"
    )


def has_pending_contradiction() -> bool:
    """检查是否有未处理的矛盾警告。"""
    data = load_self_memory()
    pending = data.get("pending_contradiction")
    return bool(pending and not pending.get("used"))


def clear_contradiction():
    """手动清除矛盾警告（在模型已纠正后调用）。"""
    data = load_self_memory()
    if data.get("pending_contradiction"):
        data["pending_contradiction"] = None
        save_self_memory(data)


# ╔═══════════════════════════════════════════╗
# ║     第八部分 · LLM 辅助提取（异步）               ║
# ╚═══════════════════════════════════════════╝

_LLM_SELF_EXTRACT_PROMPT = """从小安的以下回复中，提取所有关于她自己的陈述。

小安是一个18岁的女孩，以下是她的回复。请提取她在这个回复中说的关于她自己的任何事实或细节。

包括但不限于：
- 身份声明（我是/不是...、我有/没有...经验）
- 偏好表达（我喜欢/不喜欢/讨厌...）
- 经历描述（我做了/去过/看过/帮过...）
- 观点表达（我觉得/认为/感觉...）
- 习惯说明（我习惯/经常/总是...）
- 关系描述（XX是我的...、我和XX...）
- 能力声明（我会/不会/擅长...）
- 日常状态（我今天/现在/有点...）

请输出严格JSON数组格式，每条一个对象：
[{{"category":"preferences/experiences/opinions/habits/relationships_described/capabilities/daily_states/identity.core_facts","content":"事实内容"}}]

只提取确定的事实，不要推测。如果没有关于她自己的陈述，输出空数组[]。

小安的回复：
{reply}"""


async def extract_self_statements_llm(
    bot_reply: str,
    user_text: str = "",
    uid: str = "",
) -> None:
    """
    使用 LLM 异步提取自我陈述。不阻塞主流程，失败静默。
    """
    try:
        from .config import ds_client, DEEPSEEK_MODEL
        from .runtime_config import get_api_config

        # 优先使用运行时配置
        custom_api = get_api_config("consolidation") or get_api_config("chat")
        if custom_api:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(
                api_key=custom_api.get("api_key", "sk-UNSET"),
                base_url=custom_api.get("base_url", ""),
            )
            model = custom_api.get("model", "") or DEEPSEEK_MODEL
        else:
            client = ds_client
            model = DEEPSEEK_MODEL

        if not bot_reply or len(bot_reply.strip()) < 15:
            return
        if '我' not in bot_reply:
            return

        r = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[{
                    "role": "user",
                    "content": _LLM_SELF_EXTRACT_PROMPT.format(reply=bot_reply[:500])
                }],
                max_tokens=400,
                temperature=0.1,
            ),
            timeout=12.0,
        )

        raw = (r.choices[0].message.content or "").strip()
        if not raw or raw == "[]":
            return

        raw = re.sub(r'^```json\s*', '', raw)
        raw = re.sub(r'\s*```$', '', raw)

        try:
            items = json.loads(raw)
        except json.JSONDecodeError:
            return

        if not isinstance(items, list) or not items:
            return

        candidates = []
        for item in items:
            if not isinstance(item, dict):
                continue
            content = item.get("content", "").strip()
            category = item.get("category", "experiences")
            if not content or len(content) < 2:
                continue
            candidates.append({
                "category": category,
                "content": content,
                "confidence": 0.75,
                "is_permanent": (category != "daily_states"),
                "context_summary": f"和用户{uid}的对话中说的",
            })

        if candidates:
            written = write_self_memory(candidates, uid=uid)
            if written > 0:
                log.info(f"[self_memory LLM] 提取并写入 {written} 条自我陈述")

    except asyncio.TimeoutError:
        log.debug(f"[self_memory LLM] 超时，跳过")
    except json.JSONDecodeError:
        log.debug(f"[self_memory LLM] JSON解析失败")
    except Exception as e:
        log.debug(f"[self_memory LLM] {type(e).__name__}: {e}")


# ╔═══════════════════════════════════════════╗
# ║     第九部分 · 统计 & 调试                       ║
# ╚═══════════════════════════════════════════╝

def get_self_memory_stats() -> dict:
    """获取自我记忆统计信息。"""
    data = load_self_memory()
    stats = {"total_active": 0, "by_category": {}, "pending_conflicts": 0}

    identity = data.get("identity", {})
    for subkey in ("core_facts", "physical", "age_related", "origin"):
        lst = [e for e in identity.get(subkey, []) if not e.get("superseded")]
        count = len(lst)
        stats["by_category"][f"identity.{subkey}"] = count
        stats["total_active"] += count

    for key in ("experiences", "preferences", "opinions",
                "relationships_described", "personal_history",
                "habits", "capabilities", "daily_states"):
        lst = [e for e in data.get(key, []) if not e.get("superseded")]
        count = len(lst)
        stats["by_category"][key] = count
        stats["total_active"] += count

    pending = data.get("pending_contradiction")
    stats["pending_conflicts"] = 1 if (pending and not pending.get("used")) else 0
    stats["total_conflict_log"] = len(data.get("conflict_log", []))
    stats["last_updated"] = data.get("last_updated", "")

    return stats


def print_self_memory_report() -> str:
    """打印自我记忆报告（供调试用）。"""
    stats = get_self_memory_stats()
    lines = [
        "=" * 50,
        "  小安自我记忆报告",
        "=" * 50,
        f"总活跃条目: {stats['total_active']}",
        f"待处理矛盾: {stats['pending_conflicts']}",
        f"历史冲突数: {stats['total_conflict_log']}",
        f"最后更新: {stats['last_updated']}",
        "",
        "按类别:",
    ]
    for cat, count in sorted(stats["by_category"].items()):
        lines.append(f"  {cat}: {count}")
    return "\n".join(lines)


def run_self_memory_tests():
    """运行自我记忆提取器测试。"""
    print("=" * 60)
    print("  self_memory 提取器测试")
    print("=" * 60)

    test_cases = [
        # (小安的回复, 是否应该有候选)
        ("我喜欢安静的夜晚", True),
        ("我讨厌道德绑架", True),
        ("我以前不太会跟人说话", True),
        ("我习惯熬夜", True),
        ("我觉得善意比聪明重要", True),
        ("我和桂阁在一起感觉很安全", True),
        ("我今天有点困", True),
        ("我会一点编程", True),
        ("想知道这个怎么做吗", False),    # 不是自我陈述
        ("你说得对", False),              # 不是自我陈述
        ("嗯嗯", False),                  # 太短
        ("我昨天帮桂阁调了一晚上代码", True),
        ("我从来不喝咖啡", True),
        ("我是处女，没谈过恋爱", True),
        ("我不是一个会随便说喜欢的人", True),
        ("我18岁，不上学了", True),
        ("我家里没什么人", True),
    ]

    passed = 0
    failed = 0

    for reply, should_have in test_cases:
        candidates = extract_self_statements(reply)
        has_candidates = len(candidates) > 0

        if has_candidates == should_have:
            status = "OK"
            passed += 1
        else:
            status = "XX"
            failed += 1

        detail = f" ({len(candidates)}条)" if candidates else ""
        print(f"  [{status:2s}] 「{reply[:40]}」→ {'有' if has_candidates else '无'}{detail}")

    print(f"\n  {passed}/{passed+failed} 通过")

    # ── 矛盾检测测试 ──
    print()
    print("=" * 60)
    print("  矛盾检测测试")
    print("=" * 60)

    conflict_tests = [
        (
            {"content": "我是处女", "category": "identity.core_facts", "confirmed_count": 3},
            {"content": "我不是处女", "category": "identity.core_facts"},
            True,  # 应该检测到矛盾
        ),
        (
            {"content": "我喜欢安静", "category": "preferences", "confirmed_count": 2},
            {"content": "我讨厌安静", "category": "preferences"},
            True,  # 应该检测到矛盾
        ),
        (
            {"content": "我以前不太会说话", "category": "personal_history", "confirmed_count": 1},
            {"content": "我现在比较能聊了", "category": "experiences"},
            False,  # 不矛盾（temporal）
        ),
        (
            {"content": "我喜欢拉面", "category": "preferences", "confirmed_count": 1},
            {"content": "我喜欢火锅", "category": "preferences"},
            False,  # 不矛盾（不同对象）
        ),
        (
            {"content": "我18岁", "category": "identity.age_related", "confirmed_count": 5},
            {"content": "我20岁", "category": "identity.age_related"},
            True,  # 应该检测到矛盾
        ),
    ]

    for old, new, should_conflict in conflict_tests:
        conflict = detect_self_contradiction(new, [old])
        is_conflict = conflict is not None

        if is_conflict == should_conflict:
            status = "OK"
            passed += 1
        else:
            status = "XX"
            failed += 1

        print(f"  [{status:2s}] 冲突={is_conflict} (期望={should_conflict}) "
              f"「{old['content'][:30]}」 vs 「{new['content'][:30]}」")

    print(f"\n  全部完成: {passed}/{passed+failed} 通过")


if __name__ == "__main__":
    run_self_memory_tests()
