"""
小安记忆系统 v2.0 — 增强版
=========================
特性：
  ① 每位朋友独立记忆档案（不混淆）
  ② 共同记忆 / 群记忆（多人共享事件）
  ③ 短期记忆 → 自动归纳 → 长期记忆（三级存储）
  ④ 对话摘要（按天 / 按话题自动总结）
  ⑤ 事实库（关于每个人确定性的信息）
  ⑥ 话题索引（和谁聊过什么话题）
  ⑦ 情感轨迹（记录每个人的情绪变化）
  ⑧ 关系里程碑（记录关系中的重要时刻）
  ⑨ 跨用户检索（"我和谁聊过 XX"）
  ⑩ 重要度衰减 + 回忆强化（越想越牢，不想就淡）
  ⑪ 原子写入（防崩溃丢数据）
  ⑫ 线程安全（RLock）
"""

import os
import re
import json
import time
import asyncio
import hashlib
import threading
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from collections import defaultdict

from .logger import log

# ━━━━━━━━━━━━━━━━━━━━━━
#  全局配置
# ━━━━━━━━━━━━━━━━━━━━━━
MEM_DIR                    = "memory_data"                                  # 记忆根目录
MEM_INDEX_FILE             = os.path.join(MEM_DIR, "index.json")            # 全局索引
MEM_SHARED_FILE            = os.path.join(MEM_DIR, "shared_memories.json")  # 共同记忆
MEM_TOPIC_GRAPH_FILE       = os.path.join(MEM_DIR, "topic_graph.json")      # 话题关系图

MAX_SHORT_TERM             = 80       # 每用户短期记忆上限
MAX_LONG_TERM              = 800      # 每用户长期记忆上限
MAX_FACTS                  = 200      # 每用户事实上限
MAX_CONVERSATION_SUMMARIES = 300      # 每用户对话摘要上限
MAX_SHARED_MEMORIES        = 2000     # 共同记忆上限
MAX_EMOTIONAL_LOG          = 200      # 每用户情感记录上限

SUMMARY_TRIGGER_COUNT      = 8        # 短期记忆满几条触发一次归纳
IMPORTANCE_DECAY_DAYS      = 60       # 重要度自然衰减周期（天）
MEMORY_DECAY_ENABLED       = False    # 是否启用记忆衰减（False=永久保存不丢失）
RECALL_BOOST               = 0.05     # 每次被回忆，重要度增加
MIN_IMPORTANCE_TO_KEEP     = 0.08     # 低于此值的长期记忆可被清理
CLOSENESS_PER_MSG          = 0.15     # 每条消息增加的亲密度
CLOSENESS_MAX              = 100.0

_lock = threading.RLock()


# ╔═══════════════════════════════════════════╗
# ║          第一部分 · 基础工具函数            ║
# ╚═══════════════════════════════════════════╝

def _ensure_dirs():
    """确保目录结构存在"""
    os.makedirs(os.path.join(MEM_DIR, "users"), exist_ok=True)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _hour_str() -> str:
    return datetime.now().strftime("%H")


def _days_since(date_str: str) -> int:
    """计算距今天数"""
    try:
        dt = datetime.strptime(date_str.strip().split(" ")[0], "%Y-%m-%d")
        return max(0, (datetime.now() - dt).days)
    except Exception:
        return 0


def _gen_id(content: str = "") -> str:
    """生成 12 位唯一 ID"""
    raw = f"{content}|{time.time()}|{id(content)}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


# ── 文本相似度 ──────────────────────────

def _char_similarity(a: str, b: str) -> float:
    """字符级 Jaccard 相似度"""
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    inter = sa & sb
    union = sa | sb
    return len(inter) / len(union) if union else 0.0


def _keyword_similarity(kw_a: List[str], kw_b: List[str]) -> float:
    """关键词列表的 Jaccard 相似度"""
    if not kw_a or not kw_b:
        return 0.0
    sa, sb = set(kw_a), set(kw_b)
    inter = sa & sb
    union = sa | sb
    return len(inter) / len(union) if union else 0.0


def _relevance_score(query: str, entry: dict) -> float:
    """
    综合相关度评分 (0~1)
    考虑：关键词匹配 + 文本相似度 + 重要度 + 新鲜度 + 回忆频率
    """
    content  = entry.get("content", "")
    keywords = entry.get("keywords", [])
    importance = entry.get("importance", 0.5)
    created  = entry.get("created_at", _now_str())
    recall_count = entry.get("recall_count", 0)

    q_kw = _extract_keywords(query)

    # 四个维度
    sim_char = _char_similarity(query, content)
    sim_kw   = _keyword_similarity(q_kw, keywords) if q_kw else 0.0
    freshness = max(0.0, 1.0 - _days_since(created) / 365.0)
    recall_bonus = min(0.2, recall_count * 0.02)

    score = (sim_kw * 0.35
             + sim_char * 0.18
             + importance * 0.25
             + freshness * 0.03     # 降低新鲜度权重，旧记忆不再被压制
             + recall_bonus * 0.19)  # 提升回忆加权重，越想越牢
    return round(min(1.0, score), 4)


# ── 关键词提取 ──────────────────────────

_STOP_WORDS_CN = frozenset(
    "的了是我你他她它们在有和就不也都要会可以可能"
    "这那个吗呢吧啊哦嗯哈呀嘛啦么什么怎么为什么"
    "到说去过来上下对被把从让给用跟很太好还没"
    "但如果因为所以虽然然后或者而且因此"
)

_STOP_WORDS_EN = frozenset({
    "the", "is", "a", "an", "and", "or", "but", "in", "on", "at",
    "to", "for", "of", "with", "by", "i", "you", "he", "she", "it",
    "we", "they", "me", "my", "your", "his", "her", "its", "do",
    "did", "does", "was", "were", "be", "been", "being", "have", "has",
    "had", "will", "would", "could", "should", "may", "might", "can",
    "this", "that", "what", "how", "why", "when", "where", "who",
    "not", "no", "so", "if", "then", "than", "just", "about", "like",
})


def _extract_keywords(text: str) -> List[str]:
    """
    轻量关键词提取（无需 NLP 库）
    中文：2~4字词片段  /  英文：有效单词
    """
    if not text:
        return []
    keywords = set()

    # 英文单词
    for w in re.findall(r"[a-zA-Z]{2,}", text.lower()):
        if w not in _STOP_WORDS_EN:
            keywords.add(w)

    # 中文连续片段
    for seg in re.findall(r"[\u4e00-\u9fff]+", text):
        # 去掉纯停用词
        cleaned = ""
        for ch in seg:
            if ch not in _STOP_WORDS_CN:
                cleaned += ch
            else:
                if len(cleaned) >= 2:
                    keywords.add(cleaned[:4])
                cleaned = ""
        if len(cleaned) >= 2:
            keywords.add(cleaned[:4])

        # bigram / trigram 补充
        if len(seg) >= 2:
            for i in range(len(seg) - 1):
                bi = seg[i:i+2]
                if not all(c in _STOP_WORDS_CN for c in bi):
                    keywords.add(bi)
        if len(seg) >= 3:
            for i in range(len(seg) - 2):
                tri = seg[i:i+3]
                keywords.add(tri)

    return list(keywords)[:30]   # 最多保留 30 个


# ╔═══════════════════════════════════════════╗
# ║          第二部分 · 文件读写（原子安全）      ║
# ╚═══════════════════════════════════════════╝

def _load_json(filepath: str, default: Any = None) -> Any:
    """安全读 JSON"""
    if default is None:
        default = {}
    try:
        if os.path.exists(filepath):
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, (dict, list)):
                return data
    except Exception as e:
        log.error(f"[记忆] 读取 {filepath} 失败: {e}")
    return default


def _save_json(filepath: str, data: Any):
    """原子写 JSON（先写临时文件再 rename，防崩溃损坏）"""
    try:
        _ensure_dirs()
        tmp = filepath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, filepath)                       # 原子操作
    except Exception as e:
        log.error(f"[记忆] 保存 {filepath} 失败: {e}")


def _user_filepath(uid: str) -> str:
    """每个用户一个独立 JSON 文件"""
    return os.path.join(MEM_DIR, "users", f"{uid}.json")


# ╔═══════════════════════════════════════════╗
# ║          第三部分 · 数据结构模板             ║
# ╚═══════════════════════════════════════════╝

def _new_user_data(uid: str, name: str = "") -> dict:
    """创建全新的用户记忆档案"""
    return {
        "uid": uid,
        "name": name or uid,
        "first_seen": _now_str(),
        "last_seen": _now_str(),
        "total_messages": 0,

        # ── 用户画像 ──
        "profile": {
            "nicknames": [],               # 历史昵称
            "chat_style": "normal",        # 聊天风格: normal / 活泼 / 高冷 / 话痨 / ...
            "interests": [],               # 兴趣爱好
            "personality_tags": [],        # 性格标签
            "mood_tendency": "neutral",    # 总体情绪倾向
            "age": None,
            "gender": None,
            "location": None,
            "occupation": None,
            "birthday": None,
            "language": None,              # 常用语言
            "custom_fields": {},           # 自定义扩展
        },

        # ── 关系 ──
        "relationship": {
            "level": "stranger",
            # stranger → acquaintance → friend → close_friend → bestie
            "closeness": 0.0,              # 0~100 亲密度
            "trust": 0.0,                  # 0~100 信任度
            "title": "",                   # 他叫小安什么
            "my_title": "",                # 小安叫他什么
            "first_met_context": "",       # 初次见面的场景
            "milestones": [],              # 关系里程碑
            # e.g. {"date":"2025-06-01","event":"第一次深夜聊心事"}
        },

        # ── 短期记忆 ──  （最近的原始对话片段）
        "short_term": [],

        # ── 长期记忆 ──  （经过筛选 / 归纳的重要记忆）
        "long_term": [],

        # ── 事实库 ──    （关于此人确定性的信息，如「他养了一只猫叫咪咪」）
        "facts": [],

        # ── 对话摘要 ──  （按天 / 按话题的对话总结）
        "conversation_summaries": [],

        # ── 话题索引 ──  （记录和这个人聊过的所有话题）
        "topic_index": {},
        # e.g. {"游戏": {"count": 12, "last": "2025-06-01", "keywords": [...]}}

        # ── 情感记录 ──  （记录情绪变化轨迹）
        "emotional_log": [],
        # e.g. {"date":"...","mood":"happy","trigger":"聊到宠物","intensity":0.8}

        # ── 重要日期 ──
        "important_dates": [],
        # e.g. {"date":"06-15","label":"他的生日","year":2000}

        # ── 结构化习惯档案 ──
        "profile_habits": {
            "sleep": [],
            "diet": [],
            "chat_style": [],
            "daily_routine": [],
            "preferences": [],
            "dislikes": [],
        },

        # ── 用户功能设置 ──
        "settings": {
            "proactive_enabled": True,
            "daily_report_enabled": True,
            "tts_enabled": None,
        },

        # ── 长期事件追踪 ──
        "tracked_events": [],

        # ── 传话联系人别名 ──
        "forward_contacts": {},

        # ── 统计 ──
        "stats": {
            "total_conversations": 0,      # 总对话轮次
            "favorite_topics": {},         # 话题 → 次数
            "active_hours": {},            # "14" → 次数
            "longest_chat_date": "",       # 最长一次聊天的日期
            "longest_chat_count": 0,       # 最长一次聊天的消息数
        },

        # ── LLM 整理档案 ──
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


def _new_memory_entry(
    content: str,
    category: str = "general",
    importance: float = 0.5,
    source: str = "observed",
    context: str = "",
    tags: List[str] = None,
    related_uid: str = "",
    claude_type: str = "",
) -> dict:
    """
    通用记忆条目
    category: fact / emotion / event / preference / quote / topic / general
    source  : user_said / observed / inferred / system
    """
    return {
        "id": _gen_id(content),
        "content": content,
        "category": category,
        "importance": round(max(0.0, min(1.0, importance)), 3),
        "source": source,
        "context": context,
        "tags": tags or [],
        "keywords": _extract_keywords(content),
        "related_uid": related_uid,           # 关联的其他用户（跨用户引用）
        "created_at": _now_str(),
        "last_recalled": _now_str(),
        "recall_count": 0,
        "verified": False,
        "pinned": False,                      # 置顶（永不衰减清理）
        "claude_type": claude_type or "",    # Claude 记忆类型: user/feedback/project/reference
        # ── 场景上下文（记忆时的环境要素） ──
        "scene_topic": "",                   # 当时聊的话题
        "scene_emotion": "",                 # 当时的用户情绪
        "scene_relation": "",               # 当时的关系等级
        "scene_summary": "",                 # 当时的简短背景
    }


def _new_conversation_summary(
    topic: str,
    summary: str,
    participants: List[str] = None,
    key_points: List[str] = None,
    emotional_tone: str = "neutral",
    message_count: int = 0,
) -> dict:
    """对话摘要条目"""
    return {
        "id": _gen_id(summary),
        "date": _today_str(),
        "time": _now_str(),
        "topic": topic,
        "summary": summary,
        "participants": participants or [],
        "key_points": key_points or [],
        "keywords": _extract_keywords(topic + " " + summary),
        "emotional_tone": emotional_tone,
        "message_count": message_count,
    }


def _new_shared_memory(
    content: str,
    participants: List[str],
    category: str = "event",
    importance: float = 0.5,
) -> dict:
    """共同记忆条目（涉及多人）"""
    return {
        "id": _gen_id(content),
        "content": content,
        "participants": sorted(set(str(p) for p in participants)),
        "category": category,
        "importance": round(importance, 3),
        "created_at": _now_str(),
        "last_recalled": _now_str(),
        "recall_count": 0,
        "tags": [],
        "keywords": _extract_keywords(content),
    }


def _normalize_memory_entry(entry: dict, source_type: str = "memory") -> dict:
    """补齐新版记忆字段，兼容旧数据。"""
    if not isinstance(entry, dict):
        return {}
    entry.setdefault("source", "observed")
    entry.setdefault("verified", False)
    entry.setdefault("confidence", 0.95 if entry.get("verified") else 0.7)
    entry.setdefault("last_confirmed_at", entry.get("created_at") or entry.get("time") or "")
    entry.setdefault("superseded_by", "")
    entry.setdefault("supersedes", [])
    entry.setdefault("claude_type", "")
    entry.setdefault("evidence_level", _infer_evidence_level(entry.get("source", "observed"), entry.get("verified", False)))
    entry.setdefault("_source_type", source_type)
    # 场景上下文兼容旧数据
    entry.setdefault("scene_topic", "")
    entry.setdefault("scene_emotion", "")
    entry.setdefault("scene_relation", "")
    entry.setdefault("scene_summary", "")
    return entry


def _infer_evidence_level(source: str = "observed", verified: bool = False) -> str:
    if verified:
        return "confirmed"
    if source == "user_said":
        return "direct"
    if source == "observed":
        return "observed"
    if source == "summary":
        return "summary"
    if source == "inferred":
        return "inferred"
    return "unknown"


def _habit_bucket_for_text(text: str, category: str = "") -> str:
    text = (text or "").strip()
    category = (category or "").strip().lower()
    if any(k in text for k in ["睡", "熬夜", "早起", "午睡"]):
        return "sleep"
    if any(k in text for k in ["吃", "喝", "奶茶", "咖啡", "早餐", "夜宵", "口味"]):
        return "diet"
    if any(k in text for k in ["说话", "聊天", "语气", "回复", "表达"]):
        return "chat_style"
    if any(k in text for k in ["平时", "通常", "经常", "每天", "习惯", "作息"]):
        return "daily_routine"
    if any(k in text for k in ["不喜欢", "讨厌", "反感"]):
        return "dislikes"
    if category in {"habit", "preference"} or any(k in text for k in ["喜欢", "偏好", "爱好"]):
        return "preferences"
    return ""


def _sync_habit_profile(data: dict, content: str, category: str = ""):
    if not isinstance(data, dict) or not content:
        return
    habits = data.setdefault("profile_habits", {
        "sleep": [], "diet": [], "chat_style": [],
        "daily_routine": [], "preferences": [], "dislikes": [],
    })
    bucket = _habit_bucket_for_text(content, category)
    if not bucket:
        return
    bucket_items = habits.setdefault(bucket, [])
    if content not in bucket_items:
        bucket_items.insert(0, content)
        habits[bucket] = bucket_items[:20]


def _mark_conflict_if_needed(entries: List[dict], new_content: str) -> List[str]:
    conflicts = []
    if not new_content:
        return conflicts
    oppose_pairs = [("喜欢", "不喜欢"), ("总是", "不再"), ("经常", "很少"), ("会", "不会")]
    for item in entries:
        old_text = (item.get("content", "") or "").strip()
        if not old_text:
            continue
        for a, b in oppose_pairs:
            if (a in old_text and b in new_content) or (b in old_text and a in new_content):
                item["superseded_by"] = _gen_id(new_content)
                conflicts.append(item.get("id", ""))
                break
    return [c for c in conflicts if c]


def parse_time_range_from_text(query: str) -> Dict[str, str]:
    """把自然语言时间词转成 YYYY-MM-DD 范围。"""
    text = (query or "").strip()
    now = datetime.now()
    today = now.date()

    def _fmt(d):
        return d.strftime("%Y-%m-%d")

    if not text:
        return {"start_date": "", "end_date": "", "label": ""}
    if "今天" in text:
        return {"start_date": _fmt(today), "end_date": _fmt(today), "label": "今天"}
    if "昨天" in text:
        day = today - timedelta(days=1)
        return {"start_date": _fmt(day), "end_date": _fmt(day), "label": "昨天"}
    if "前天" in text:
        day = today - timedelta(days=2)
        return {"start_date": _fmt(day), "end_date": _fmt(day), "label": "前天"}
    if "最近" in text:
        day = today - timedelta(days=7)
        return {"start_date": _fmt(day), "end_date": _fmt(today), "label": "最近7天"}
    if "这周" in text:
        start = today - timedelta(days=today.weekday())
        return {"start_date": _fmt(start), "end_date": _fmt(today), "label": "这周"}
    if "上周" in text:
        this_week = today - timedelta(days=today.weekday())
        start = this_week - timedelta(days=7)
        end = this_week - timedelta(days=1)
        return {"start_date": _fmt(start), "end_date": _fmt(end), "label": "上周"}
    if "本月" in text:
        start = today.replace(day=1)
        return {"start_date": _fmt(start), "end_date": _fmt(today), "label": "本月"}
    if "上个月" in text:
        month_end = today.replace(day=1) - timedelta(days=1)
        month_start = month_end.replace(day=1)
        return {"start_date": _fmt(month_start), "end_date": _fmt(month_end), "label": "上个月"}
    m = re.search(r"([0-9]{4}-[0-9]{2}-[0-9]{2})", text)
    if m:
        date_str = m.group(1)
        return {"start_date": date_str, "end_date": date_str, "label": date_str}
    return {"start_date": "", "end_date": "", "label": ""}


# ╔═══════════════════════════════════════════╗
# ║          第四部分 · 用户记忆 CRUD           ║
# ╚═══════════════════════════════════════════╝

def _load_user(uid: str) -> dict:
    """加载用户档案（不存在则返回空 dict）"""
    uid = str(uid).strip()
    fp = _user_filepath(uid)
    data = _load_json(fp, default=None)
    return data if isinstance(data, dict) and data.get("uid") else {}


def _save_user(data: dict):
    """保存用户档案"""
    uid = data.get("uid", "")
    if not uid:
        return
    _save_json(_user_filepath(uid), data)


def _get_or_create_user(uid: str, name: str = "") -> dict:
    """获取用户档案，不存在则创建"""
    uid = str(uid).strip()
    if not uid:
        log.warning("[记忆] uid 为空，跳过")
        return {}
    data = _load_user(uid)
    if not data:
        data = _new_user_data(uid, name)
        _save_user(data)
        _index_user(uid, name)
        log.info(f"[记忆] 新用户建档: {uid} ({name})")
    elif name and name != data.get("name"):
        # 更新昵称
        old_name = data.get("name", "")
        if old_name and old_name != uid and old_name not in data["profile"]["nicknames"]:
            data["profile"]["nicknames"].append(old_name)
        data["name"] = name
        _save_user(data)
        _index_user(uid, name)
    return data


# ── 全局索引 ──────────────────────────

def _load_index() -> dict:
    return _load_json(MEM_INDEX_FILE, {"users": {}})


def _save_index(idx: dict):
    _save_json(MEM_INDEX_FILE, idx)


def _index_user(uid: str, name: str = ""):
    """在全局索引中注册用户"""
    with _lock:
        idx = _load_index()
        idx.setdefault("users", {})
        idx["users"][uid] = {
            "name": name or uid,
            "last_seen": _now_str(),
        }
        _save_index(idx)


def get_all_known_users() -> Dict[str, str]:
    """返回所有认识的用户 {uid: name}"""
    with _lock:
        idx = _load_index()
        return {k: v.get("name", k) for k, v in idx.get("users", {}).items()}


# ╔═══════════════════════════════════════════╗
# ║          第五部分 · 记忆写入（核心 API）      ║
# ╚═══════════════════════════════════════════╝

def init():
    """初始化记忆系统（启动时调用一次）"""
    _ensure_dirs()
    if not os.path.exists(MEM_INDEX_FILE):
        _save_json(MEM_INDEX_FILE, {"users": {}})
    if not os.path.exists(MEM_SHARED_FILE):
        _save_json(MEM_SHARED_FILE, {"memories": []})
    log.info("[记忆] 记忆系统 v2.0 已初始化")


def record_message(uid: str, name: str, message: str,
                   is_bot: bool = False, group_id: str = ""):
    """
    记录一条消息（对话的最小单位）
    每条消息都会进入短期记忆，并自动触发归纳。
    """
    if not uid or not message:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid, name)
        if not data:
            return

        # 更新基本信息
        data["last_seen"] = _now_str()
        data["total_messages"] = data.get("total_messages", 0) + 1

        # 更新亲密度
        rel = data["relationship"]
        rel["closeness"] = min(CLOSENESS_MAX,
                               rel.get("closeness", 0) + CLOSENESS_PER_MSG)
        _update_relationship_level(rel)

        # 更新活跃时段统计
        hour = _hour_str()
        stats = data.setdefault("stats", {})
        active_hours = stats.setdefault("active_hours", {})
        active_hours[hour] = active_hours.get(hour, 0) + 1

        # 写入短期记忆
        entry = {
            "id": _gen_id(message),
            "role": "bot" if is_bot else "user",
            "content": message,
            "time": _now_str(),
            "group_id": group_id,
            "keywords": _extract_keywords(message),
        }
        data["short_term"].append(entry)

        # 短期记忆超限 → 触发归纳
        if len(data["short_term"]) >= MAX_SHORT_TERM:
            _consolidate_short_term(data)

        # 定期触发小结
        user_msgs = [e for e in data["short_term"] if e.get("role") == "user"]
        if len(user_msgs) >= SUMMARY_TRIGGER_COUNT and len(user_msgs) % SUMMARY_TRIGGER_COUNT == 0:
            _auto_micro_summary(data)

        _save_user(data)


def add_fact(uid: str, fact: str, category: str = "fact",
             importance: float = 0.7, source: str = "observed",
             verified: bool = False, claude_type: str = ""):
    """
    添加一条事实到用户的事实库
    自动去重（如果已有高度相似的事实，则更新而非新增）
    """
    if not uid or not fact:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        facts = data.setdefault("facts", [])

        # 检查是否已有相似事实
        new_kw = _extract_keywords(fact)
        for existing in facts:
            sim = _keyword_similarity(new_kw, existing.get("keywords", []))
            if sim > 0.6 or _char_similarity(fact, existing["content"]) > 0.7:
                # 更新已有事实
                existing["content"] = fact
                existing["keywords"] = new_kw
                existing["importance"] = max(existing.get("importance", 0), importance)
                existing["last_recalled"] = _now_str()
                existing["verified"] = existing.get("verified", False) or verified
                existing["confidence"] = max(existing.get("confidence", 0.7), 0.95 if verified else 0.8)
                existing["last_confirmed_at"] = _now_str() if verified else existing.get("last_confirmed_at", "")
                existing["source"] = source or existing.get("source", "observed")
                existing["evidence_level"] = _infer_evidence_level(existing.get("source", "observed"), existing.get("verified", False))
                _sync_habit_profile(data, fact, category)
                log.info(f"[记忆] 更新事实 [{uid}]: {fact}")
                _save_user(data)
                return

        # 新事实
        entry = _new_memory_entry(fact, category, importance, source, claude_type=claude_type)
        entry["verified"] = verified
        entry["confidence"] = 0.95 if verified else (0.88 if source == "user_said" else 0.72)
        entry["last_confirmed_at"] = _now_str() if verified or source == "user_said" else ""
        entry["evidence_level"] = _infer_evidence_level(source, verified)
        entry["supersedes"] = _mark_conflict_if_needed(facts, fact)
        facts.append(_normalize_memory_entry(entry, "fact"))
        _sync_habit_profile(data, fact, category)

        # 超限清理
        if len(facts) > MAX_FACTS:
            facts.sort(key=lambda x: x.get("importance", 0), reverse=True)
            data["facts"] = facts[:MAX_FACTS]

        log.info(f"[记忆-STORE] uid={uid} | type=fact | cat={category} | {fact[:80]}")
        _save_user(data)


def add_long_term_memory(uid: str, content: str,
                         category: str = "general",
                         importance: float = 0.6,
                         source: str = "observed",
                         context: str = "",
                         tags: List[str] = None,
                         pinned: bool = False,
                         claude_type: str = ""):
    """手动添加一条长期记忆"""
    if not uid or not content:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        lt = data.setdefault("long_term", [])

        # 去重
        new_kw = _extract_keywords(content)
        for existing in lt:
            if _keyword_similarity(new_kw, existing.get("keywords", [])) > 0.65:
                existing["content"] = content
                existing["keywords"] = new_kw
                existing["importance"] = max(existing.get("importance", 0), importance)
                existing["last_recalled"] = _now_str()
                existing["source"] = source or existing.get("source", "observed")
                existing["confidence"] = max(existing.get("confidence", 0.65), 0.85 if source == "user_said" else 0.7)
                existing["evidence_level"] = _infer_evidence_level(existing.get("source", "observed"), existing.get("verified", False))
                _sync_habit_profile(data, content, category)
                _save_user(data)
                return

        entry = _new_memory_entry(content, category, importance, source, context, tags, claude_type=claude_type)
        entry["pinned"] = pinned
        entry["confidence"] = 0.85 if source == "user_said" else 0.68
        entry["evidence_level"] = _infer_evidence_level(source, False)
        entry["supersedes"] = _mark_conflict_if_needed(lt, content)
        lt.append(_normalize_memory_entry(entry, "long_term"))
        _sync_habit_profile(data, content, category)
        log.info(f"[记忆-STORE] uid={uid} | type=long_term | cat={category} | {content[:80]}")

        # 超限清理（保留 pinned 的）
        if len(lt) > MAX_LONG_TERM:
            pinned_items = [m for m in lt if m.get("pinned")]
            normal_items = [m for m in lt if not m.get("pinned")]
            normal_items.sort(key=lambda x: x.get("importance", 0), reverse=True)
            data["long_term"] = pinned_items + normal_items[:MAX_LONG_TERM - len(pinned_items)]

        _save_user(data)


def add_conversation_summary(uid: str, topic: str, summary: str,
                             key_points: List[str] = None,
                             emotional_tone: str = "neutral",
                             participants: List[str] = None,
                             message_count: int = 0):
    """添加一条对话摘要"""
    if not uid or not summary:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        cs = data.setdefault("conversation_summaries", [])
        entry = _new_conversation_summary(
            topic, summary, participants, key_points, emotional_tone, message_count
        )
        entry["source"] = "summary"
        entry["confidence"] = 0.6
        entry["verified"] = False
        entry["last_confirmed_at"] = ""
        entry["superseded_by"] = ""
        entry["supersedes"] = []
        entry["evidence_level"] = "summary"
        cs.append(entry)

        # 更新话题索引
        if topic:
            ti = data.setdefault("topic_index", {})
            if topic not in ti:
                ti[topic] = {"count": 0, "last": "", "keywords": []}
            ti[topic]["count"] += 1
            ti[topic]["last"] = _today_str()
            ti[topic]["keywords"] = list(set(
                ti[topic].get("keywords", []) + _extract_keywords(topic)
            ))[:20]

            # 更新统计
            stats = data.setdefault("stats", {})
            ft = stats.setdefault("favorite_topics", {})
            ft[topic] = ft.get(topic, 0) + 1

        # 超限
        if len(cs) > MAX_CONVERSATION_SUMMARIES:
            data["conversation_summaries"] = cs[-MAX_CONVERSATION_SUMMARIES:]

        _save_user(data)


def log_emotion(uid: str, mood: str, trigger: str = "",
                intensity: float = 0.5):
    """记录情绪快照"""
    if not uid:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        el = data.setdefault("emotional_log", [])
        el.append({
            "date": _now_str(),
            "mood": mood,
            "trigger": trigger,
            "intensity": round(max(0.0, min(1.0, intensity)), 2),
        })

        # 更新情绪倾向
        recent = el[-20:]
        mood_counts = defaultdict(int)
        for e in recent:
            mood_counts[e.get("mood", "neutral")] += 1
        if mood_counts:
            data["profile"]["mood_tendency"] = max(mood_counts, key=mood_counts.get)

        # 超限
        if len(el) > MAX_EMOTIONAL_LOG:
            data["emotional_log"] = el[-MAX_EMOTIONAL_LOG:]

        _save_user(data)


def add_relationship_milestone(uid: str, event: str,
                               importance: float = 0.8):
    """记录关系里程碑"""
    if not uid or not event:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        ms = data["relationship"].setdefault("milestones", [])
        ms.append({
            "date": _now_str(),
            "event": event,
            "importance": importance,
        })
        # 同时写入长期记忆
        add_long_term_memory(uid, f"关系里程碑：{event}",
                             category="event", importance=importance, pinned=True)
        _save_user(data)


def add_important_date(uid: str, date_str: str, label: str,
                       year: Optional[int] = None):
    """添加重要日期（如生日、纪念日）"""
    if not uid or not date_str or not label:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        dates = data.setdefault("important_dates", [])
        # 去重
        for d in dates:
            if d.get("label") == label:
                d["date"] = date_str
                d["year"] = year
                _save_user(data)
                return

        dates.append({"date": date_str, "label": label, "year": year})

        # 如果是生日，写入 profile
        if "生日" in label or "birthday" in label.lower():
            data["profile"]["birthday"] = date_str

        _save_user(data)


def update_profile(uid: str, **kwargs):
    """
    更新用户画像的任意字段
    e.g. update_profile("123", age=20, gender="男", interests=["游戏","音乐"])
    """
    if not uid:
        return
    uid = str(uid).strip()

    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return

        profile = data.setdefault("profile", {})

        for key, value in kwargs.items():
            if key == "interests" and isinstance(value, list):
                existing = set(profile.get("interests", []))
                existing.update(value)
                profile["interests"] = list(existing)
            elif key == "personality_tags" and isinstance(value, list):
                existing = set(profile.get("personality_tags", []))
                existing.update(value)
                profile["personality_tags"] = list(existing)
            elif key == "nicknames" and isinstance(value, list):
                existing = set(profile.get("nicknames", []))
                existing.update(value)
                profile["nicknames"] = list(existing)
            else:
                profile[key] = value

        _save_user(data)


def get_user_settings(uid: str) -> dict:
    if not uid:
        return {}
    uid = str(uid).strip()
    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return {}
        settings = data.setdefault("settings", {})
        settings.setdefault("proactive_enabled", True)
        settings.setdefault("daily_report_enabled", True)
        settings.setdefault("tts_enabled", None)
        _save_user(data)
        return dict(settings)


def _normalize_forward_contacts(data: dict) -> dict:
    contacts = data.setdefault("forward_contacts", {})
    normalized = {}
    if isinstance(contacts, dict):
        for alias, value in contacts.items():
            alias_key = str(alias or "").strip()
            uid_text = str(value or "").strip()
            if alias_key and uid_text.isdigit():
                normalized[alias_key] = uid_text
    data["forward_contacts"] = normalized
    return normalized


def remember_forward_contact(uid: str, alias: str, target_uid: str) -> dict:
    if not uid or not alias or not target_uid:
        return {}
    uid = str(uid).strip()
    alias = str(alias).strip()
    target_uid = str(target_uid).strip()
    if not alias or not target_uid.isdigit():
        return {}
    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return {}
        contacts = _normalize_forward_contacts(data)
        contacts[alias] = target_uid
        _save_user(data)
        return dict(contacts)


def resolve_forward_contact(uid: str, alias: str) -> str:
    if not uid or not alias:
        return ""
    uid = str(uid).strip()
    alias = str(alias).strip()
    if not alias:
        return ""
    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return ""
        contacts = _normalize_forward_contacts(data)
        if alias in contacts:
            return contacts[alias]
        for saved_alias, target_uid in contacts.items():
            if alias in saved_alias or saved_alias in alias:
                return target_uid
        return ""


def update_user_settings(uid: str, **kwargs) -> dict:
    if not uid:
        return {}
    uid = str(uid).strip()
    allowed_keys = {"proactive_enabled", "daily_report_enabled", "tts_enabled"}
    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return {}
        settings = data.setdefault("settings", {})
        settings.setdefault("proactive_enabled", True)
        settings.setdefault("daily_report_enabled", True)
        settings.setdefault("tts_enabled", None)
        for key, value in kwargs.items():
            if key in allowed_keys:
                settings[key] = value
        _save_user(data)
        return dict(settings)


def track_event(uid: str, title: str, detail: str = "",
                category: str = "general", status: str = "active") -> dict:
    if not uid or not title:
        return {}
    uid = str(uid).strip()
    with _lock:
        data = _get_or_create_user(uid)
        if not data:
            return {}
        events = data.setdefault("tracked_events", [])
        now = _now_str()
        for event in events:
            if event.get("title") == title and event.get("status") == status:
                if detail:
                    event["detail"] = detail
                event["category"] = category or event.get("category", "general")
                event["updated_at"] = now
                _save_user(data)
                return dict(event)
        entry = {
            "id": _gen_id(title + detail),
            "title": title,
            "detail": detail,
            "category": category,
            "status": status,
            "created_at": now,
            "updated_at": now,
        }
        events.append(entry)
        data["tracked_events"] = events[-40:]
        _save_user(data)
        return dict(entry)


def update_tracked_event_status(uid: str, keyword: str,
                                status: str = "done") -> dict:
    if not uid or not keyword:
        return {}
    uid = str(uid).strip()
    status = (status or "done").strip() or "done"
    with _lock:
        data = _load_user(uid)
        if not data:
            return {}
        events = data.get("tracked_events", [])
        for event in sorted(events, key=lambda x: x.get("updated_at", x.get("created_at", "")), reverse=True):
            haystack = f"{event.get('title', '')} {event.get('detail', '')}"
            if keyword in haystack:
                event["status"] = status
                event["updated_at"] = _now_str()
                _save_user(data)
                return dict(event)
    return {}


def replace_user_memory(uid: str, old_text: str, new_text: str,
                        source: str = "user_said") -> dict:
    if not uid or not old_text or not new_text:
        return {"replaced": 0, "entry": {}, "conflicts": 0}
    uid = str(uid).strip()
    old_text = old_text.strip()
    new_text = new_text.strip()
    if not old_text or not new_text:
        return {"replaced": 0, "entry": {}, "conflicts": 0}

    with _lock:
        data = _load_user(uid)
        if not data:
            return {"replaced": 0, "entry": {}, "conflicts": 0}

        replaced = 0
        conflict_count = 0

        for source_key in ["facts", "long_term", "short_term"]:
            items = data.get(source_key, [])
            kept = []
            for item in items:
                content = item.get("content", "")
                if old_text in content or old_text in " ".join(item.get("keywords", [])):
                    replaced += 1
                    if source_key in ("facts", "long_term") and not item.get("superseded_by"):
                        item["superseded_by"] = _gen_id(new_text)
                        conflict_count += 1
                    continue
                kept.append(item)
            data[source_key] = kept

        summaries = data.get("conversation_summaries", [])
        kept_summaries = []
        for item in summaries:
            text = (item.get("summary", "") or "") + " " + (item.get("topic", "") or "")
            if old_text in text:
                replaced += 1
                continue
            kept_summaries.append(item)
        data["conversation_summaries"] = kept_summaries

        if replaced <= 0:
            return {"replaced": 0, "entry": {}, "conflicts": 0}

        facts = data.setdefault("facts", [])
        entry = _new_memory_entry(new_text, "memory_fix", 0.92, source)
        entry["verified"] = True
        entry["confidence"] = 0.98
        entry["last_confirmed_at"] = _now_str()
        entry["evidence_level"] = "confirmed"
        entry["supersedes"] = _mark_conflict_if_needed(facts, new_text)
        if entry["supersedes"]:
            conflict_count += len(entry["supersedes"])
        normalized = _normalize_memory_entry(entry, "fact")
        facts.insert(0, normalized)
        data["facts"] = facts[:MAX_FACTS]
        _sync_habit_profile(data, new_text, "memory_fix")
        _save_user(data)
        return {"replaced": replaced, "entry": dict(normalized), "conflicts": conflict_count}


def list_tracked_events(uid: str, status: str = "") -> List[dict]:
    if not uid:
        return []
    uid = str(uid).strip()
    with _lock:
        data = _load_user(uid)
        if not data:
            return []
        events = list(data.get("tracked_events", []))
    if status:
        events = [e for e in events if e.get("status") == status]
    events.sort(key=lambda x: x.get("updated_at", x.get("created_at", "")), reverse=True)
    return events


def summarize_weekly_review(uid: str) -> dict:
    if not uid:
        return {}
    uid = str(uid).strip()
    with _lock:
        data = _load_user(uid)
        if not data:
            return {}
        name = data.get("name", uid)
    recent = recall_recent(uid, days=7, limit=30)
    habits = summarize_habits(uid, limit=6)
    events = list_tracked_events(uid, status="active")[:6]
    topic_counts = {}
    for item in recent:
        topic = item.get("_topic") or item.get("category") or "聊天"
        topic_counts[topic] = topic_counts.get(topic, 0) + 1
    top_topics = [k for k, _ in sorted(topic_counts.items(), key=lambda x: x[1], reverse=True)[:5]]
    emotion_counts = {}
    with _lock:
        data = _load_user(uid)
        for e in data.get("emotional_log", [])[-20:]:
            mood = e.get("mood", "neutral")
            emotion_counts[mood] = emotion_counts.get(mood, 0) + 1
    return {
        "name": name,
        "recent": recent,
        "habits": habits,
        "events": events,
        "top_topics": top_topics,
        "emotion_counts": emotion_counts,
    }


def build_weekly_review_text(uid: str) -> str:
    review = summarize_weekly_review(uid)
    if not review:
        return "这周还没有足够的记录，暂时总结不出来。"
    lines = [f"【{review['name']} 的本周回顾】"]
    if review.get("top_topics"):
        lines.append("本周高频话题：" + "、".join(review["top_topics"][:5]))
    if review.get("events"):
        lines.append("正在推进的事：")
        for event in review["events"][:5]:
            detail = event.get("detail", "")
            lines.append(f"  · {event.get('title', '')}" + (f"：{detail[:40]}" if detail else ""))
    if review.get("habits"):
        lines.append("近期稳定偏好/习惯：")
        for text in review["habits"][:5]:
            lines.append(f"  · {text[:80]}")
    if review.get("recent"):
        lines.append("最近一周提到过：")
        for item in review["recent"][:6]:
            content = (item.get("content", "") or item.get("summary", "") or "").strip()
            created = item.get("created_at", "") or item.get("time", "") or item.get("date", "")
            if content:
                lines.append(f"  · [{created[:10]}] {content[:80]}")
    if review.get("emotion_counts"):
        sorted_emotions = sorted(review["emotion_counts"].items(), key=lambda x: x[1], reverse=True)
        emo_text = "、".join(f"{k}:{v}" for k, v in sorted_emotions[:4])
        lines.append(f"情绪分布：{emo_text}")
    return "\n".join(lines)


# ╔═══════════════════════════════════════════╗
# ║          第六部分 · 共同记忆 / 群记忆        ║
# ╚═══════════════════════════════════════════╝

def add_shared_memory(content: str, participants: List[str],
                      category: str = "event",
                      importance: float = 0.5):
    """
    添加一条共同记忆（涉及多位用户）
    participants: uid 列表
    """
    if not content or not participants or len(participants) < 2:
        return

    with _lock:
        shared = _load_json(MEM_SHARED_FILE, {"memories": []})
        memories = shared.setdefault("memories", [])

        entry = _new_shared_memory(content, participants, category, importance)
        memories.append(entry)

        if len(memories) > MAX_SHARED_MEMORIES:
            memories.sort(key=lambda x: x.get("importance", 0), reverse=True)
            shared["memories"] = memories[:MAX_SHARED_MEMORIES]

        _save_json(MEM_SHARED_FILE, shared)
        log.info(f"[记忆] 共同记忆: {content[:40]}... 参与者: {participants}")


def get_shared_memories(uid: str = "", uid2: str = "",
                        keyword: str = "",
                        limit: int = 20) -> List[dict]:
    """
    检索共同记忆
    - 指定一个 uid：返回该用户参与的所有共同记忆
    - 指定两个 uid：返回两人共同的记忆
    - 指定 keyword：按关键词过滤
    """
    with _lock:
        shared = _load_json(MEM_SHARED_FILE, {"memories": []})
        memories = shared.get("memories", [])
        results = []

        for m in memories:
            parts = m.get("participants", [])
            if uid and str(uid) not in parts:
                continue
            if uid2 and str(uid2) not in parts:
                continue
            if keyword:
                if (keyword not in m.get("content", "") and
                    keyword not in " ".join(m.get("keywords", []))):
                    continue
            results.append(m)

        # 按重要度+时间排序
        results.sort(key=lambda x: (
            x.get("importance", 0),
            x.get("created_at", "")
        ), reverse=True)

        # 标记已回忆
        for r in results[:limit]:
            _boost_shared_recall(r["id"])

        return results[:limit]


def _boost_shared_recall(mem_id: str):
    """回忆一条共同记忆时，增加其重要度"""
    shared = _load_json(MEM_SHARED_FILE, {"memories": []})
    for m in shared.get("memories", []):
        if m.get("id") == mem_id:
            m["recall_count"] = m.get("recall_count", 0) + 1
            m["last_recalled"] = _now_str()
            m["importance"] = min(1.0, m.get("importance", 0.5) + RECALL_BOOST)
            break
    _save_json(MEM_SHARED_FILE, shared)


# ╔═══════════════════════════════════════════╗
# ║          第七部分 · 记忆检索（核心 API）      ║
# ╚═══════════════════════════════════════════╝

def recall(uid: str, query: str = "", limit: int = 15,
           categories: List[str] = None,
           include_facts: bool = True,
           include_long_term: bool = True,
           include_summaries: bool = True,
           include_short_term: bool = False) -> List[dict]:
    """
    综合回忆：按相关度从高到低返回记忆
    这是最常用的检索函数。
    """
    if not uid:
        return []
    uid = str(uid).strip()

    with _lock:
        data = _load_user(uid)
        if not data:
            return []

        candidates = []

        # 事实
        if include_facts:
            for m in data.get("facts", []):
                if categories and m.get("category") not in categories:
                    continue
                m["_source_type"] = "fact"
                candidates.append(m)

        # 长期记忆
        if include_long_term:
            for m in data.get("long_term", []):
                if categories and m.get("category") not in categories:
                    continue
                m["_source_type"] = "long_term"
                candidates.append(m)

        # 对话摘要
        if include_summaries:
            for m in data.get("conversation_summaries", []):
                adapted = {
                    "content": m.get("summary", ""),
                    "keywords": m.get("keywords", []),
                    "importance": 0.5,
                    "created_at": m.get("time", ""),
                    "recall_count": 0,
                    "category": "summary",
                    "_source_type": "summary",
                    "_topic": m.get("topic", ""),
                    "_key_points": m.get("key_points", []),
                }
                candidates.append(adapted)

        # 短期记忆
        if include_short_term:
            for m in data.get("short_term", []):
                adapted = {
                    "content": m.get("content", ""),
                    "keywords": m.get("keywords", []),
                    "importance": 0.3,
                    "created_at": m.get("time", ""),
                    "recall_count": 0,
                    "category": "short_term",
                    "_source_type": "short_term",
                    "_role": m.get("role", "user"),
                }
                candidates.append(adapted)

        if not candidates:
            return []

        # 评分
        if query:
            for c in candidates:
                c["_score"] = _relevance_score(query, c)
            candidates.sort(key=lambda x: x.get("_score", 0), reverse=True)
        else:
            # 无 query 时按重要度 + 新鲜度排序
            candidates.sort(key=lambda x: (
                x.get("importance", 0) * 0.6 +
                (1.0 - _days_since(x.get("created_at", _now_str())) / 365.0) * 0.4
            ), reverse=True)

        results = candidates[:limit]

        # 回忆强化
        for r in results:
            _boost_memory_recall(uid, r)

        return results


def recall_about_topic(uid: str, topic: str, limit: int = 10) -> List[dict]:
    """回忆和某个用户聊过的某个话题"""
    return recall(uid, query=topic, limit=limit,
                  include_summaries=True, include_long_term=True)


def recall_recent(uid: str, days: int = 7, limit: int = 20) -> List[dict]:
    """回忆最近 N 天的内容"""
    if not uid:
        return []
    uid = str(uid).strip()

    with _lock:
        data = _load_user(uid)
        if not data:
            return []

        results = []
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        for source_key in ["short_term", "long_term", "facts", "conversation_summaries"]:
            for m in data.get(source_key, []):
                time_field = m.get("created_at") or m.get("time") or ""
                if time_field >= cutoff:
                    m["_source_type"] = source_key
                    results.append(m)

        results.sort(key=lambda x: x.get("created_at") or x.get("time", ""),
                     reverse=True)
        return results[:limit]


def get_user_profile_summary(uid: str) -> str:
    """获取用户画像的文本摘要（可直接喂给 LLM）"""
    if not uid:
        return ""
    uid = str(uid).strip()

    with _lock:
        data = _load_user(uid)
        if not data:
            return ""

        name = data.get("name", uid)
        profile = data.get("profile", {})
        rel = data.get("relationship", {})
        stats = data.get("stats", {})
        facts = data.get("facts", [])

        lines = [f"【{name} 的记忆档案】"]

        # 基本信息
        info_parts = []
        if profile.get("age"):
            info_parts.append(f"年龄{profile['age']}")
        if profile.get("gender"):
            info_parts.append(profile["gender"])
        if profile.get("location"):
            info_parts.append(f"在{profile['location']}")
        if profile.get("occupation"):
            info_parts.append(f"职业是{profile['occupation']}")
        if info_parts:
            lines.append("基本信息：" + "，".join(info_parts))

        # 关系
        level_map = {
            "stranger": "陌生人", "acquaintance": "认识",
            "friend": "朋友", "close_friend": "好朋友", "bestie": "挚友"
        }
        level_cn = level_map.get(rel.get("level", "stranger"), "未知")
        lines.append(f"关系：{level_cn}（亲密度{rel.get('closeness', 0):.0f}/100）")
        if rel.get("my_title"):
            lines.append(f"我叫他：{rel['my_title']}")
        if rel.get("title"):
            lines.append(f"他叫我：{rel['title']}")

        # 兴趣
        if profile.get("interests"):
            lines.append(f"兴趣：{', '.join(profile['interests'][:10])}")

        # 性格
        if profile.get("personality_tags"):
            lines.append(f"性格：{', '.join(profile['personality_tags'][:8])}")

        # 情绪倾向
        lines.append(f"最近情绪倾向：{profile.get('mood_tendency', 'neutral')}")

        # 重要事实（最多 10 条）
        if facts:
            top_facts = sorted(facts, key=lambda x: x.get("importance", 0), reverse=True)[:10]
            lines.append("重要事实：")
            for f in top_facts:
                lines.append(f"  · {f['content']}")

        # 常聊话题
        ft = stats.get("favorite_topics", {})
        if ft:
            sorted_topics = sorted(ft.items(), key=lambda x: x[1], reverse=True)[:8]
            topic_str = "、".join([f"{t}({c}次)" for t, c in sorted_topics])
            lines.append(f"常聊话题：{topic_str}")

        # 互动统计
        lines.append(f"总消息数：{data.get('total_messages', 0)}")
        lines.append(f"初次见面：{data.get('first_seen', '未知')}")
        lines.append(f"最后互动：{data.get('last_seen', '未知')}")

        # 里程碑
        ms = rel.get("milestones", [])
        if ms:
            lines.append("关系里程碑：")
            for m in ms[-5:]:
                lines.append(f"  · [{m.get('date', '')}] {m.get('event', '')}")

        return "\n".join(lines)


def get_context_for_chat(uid: str, current_message: str = "",
                         max_tokens_hint: int = 1500) -> str:
    """
    获取用于当前对话的记忆上下文（直接喂给 LLM 的 system prompt 片段）
    智能组合：画像 + 相关记忆 + 最近记忆
    """
    if not uid:
        return ""
    uid = str(uid).strip()

    parts = []

    # 1. 用户画像
    profile_text = get_user_profile_summary(uid)
    if profile_text:
        parts.append(profile_text)

    # 2. 与当前消息相关的记忆
    if current_message:
        related = recall(uid, query=current_message, limit=8)
        if related:
            lines = ["【相关记忆】"]
            for r in related:
                src = r.get("_source_type", "")
                content = r.get("content", "")
                if content:
                    prefix = {"fact": "📌", "long_term": "💭",
                              "summary": "📝", "short_term": "💬"}.get(src, "·")
                    lines.append(f"  {prefix} {content[:100]}")
            parts.append("\n".join(lines))

    # 3. 最近的对话摘要
    with _lock:
        data = _load_user(uid)
    if data:
        recent_summaries = data.get("conversation_summaries", [])[-3:]
        if recent_summaries:
            lines = ["【最近对话摘要】"]
            for s in recent_summaries:
                topic = s.get("topic", "")
                summary = s.get("summary", "")
                date = s.get("date", "")
                lines.append(f"  [{date}] {topic}: {summary[:80]}")
            parts.append("\n".join(lines))

    result = "\n\n".join(parts)

    # 简单的长度控制
    if len(result) > max_tokens_hint * 2:
        result = result[:max_tokens_hint * 2] + "\n...(记忆过多，已截断)"

    return result


# ╔═══════════════════════════════════════════╗
# ║         第八部分 · 跨用户检索               ║
# ╚═══════════════════════════════════════════╝



def recall_by_time_range(uid: str, start_date: str = "", end_date: str = "",
                         limit: int = 30, query: str = "") -> List[dict]:
    """按时间范围回忆当前用户的记忆。日期格式支持 YYYY-MM-DD。"""
    if not uid:
        return []
    uid = str(uid).strip()

    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d") if start_date else None
    except Exception:
        start_dt = None
    try:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d") if end_date else None
    except Exception:
        end_dt = None
    if end_dt:
        end_dt = end_dt + timedelta(days=1)

    with _lock:
        data = _load_user(uid)
        if not data:
            return []

        results = []
        for source_key in ["facts", "long_term", "conversation_summaries", "short_term"]:
            for m in data.get(source_key, []):
                created = m.get("created_at") or m.get("time") or m.get("date") or ""
                if not created:
                    continue
                try:
                    dt = datetime.strptime(created[:10], "%Y-%m-%d")
                except Exception:
                    continue
                if start_dt and dt < start_dt:
                    continue
                if end_dt and dt >= end_dt:
                    continue

                item = dict(m)
                if source_key == "conversation_summaries":
                    item = {
                        "content": m.get("summary", ""),
                        "keywords": m.get("keywords", []),
                        "importance": 0.5,
                        "created_at": m.get("date", "") or created,
                        "category": "summary",
                        "_source_type": "summary",
                        "_topic": m.get("topic", ""),
                    }
                else:
                    item["_source_type"] = source_key

                if query:
                    item["_score"] = _relevance_score(query, item)
                results.append(item)

    if query:
        results.sort(key=lambda x: (x.get("_score", 0), x.get("importance", 0)), reverse=True)
    else:
        results.sort(key=lambda x: (x.get("created_at", ""), x.get("importance", 0)), reverse=True)
    return results[:limit]


def summarize_habits(uid: str, limit: int = 12) -> List[str]:
    """汇总某个用户的稳定习惯/偏好，只返回当前用户自己的记忆。"""
    if not uid:
        return []
    uid = str(uid).strip()
    with _lock:
        data = _load_user(uid)
        if not data:
            return []

        candidates = []
        habits_map = data.get("profile_habits", {})
        for bucket in ["sleep", "diet", "chat_style", "daily_routine", "preferences", "dislikes"]:
            for text in habits_map.get(bucket, [])[:6]:
                if text:
                    candidates.append((0.92, text))

        for f in data.get("facts", []):
            cat = f.get("category", "")
            content = (f.get("content", "") or "").strip()
            if not content:
                continue
            if cat in ("habit", "preference", "identity", "relationship", "fact"):
                candidates.append((f.get("importance", 0.5), content))
        for m in data.get("long_term", []):
            content = (m.get("content", "") or "").strip()
            if not content:
                continue
            text = content.lower()
            if any(k in text for k in ["习惯", "经常", "总是", "喜欢", "不喜欢", "平时", "通常"]):
                candidates.append((m.get("importance", 0.4), content))

    seen = set()
    habits = []
    for _, text in sorted(candidates, key=lambda x: x[0], reverse=True):
        key = text[:40]
        if key in seen:
            continue
        seen.add(key)
        habits.append(text)
        if len(habits) >= limit:
            break
    return habits


def build_precise_memory_context(uid: str, current_message: str = "",
                                 max_items: int = 10) -> str:
    """构建更严格的记忆上下文，强调用户隔离、证据化和禁止编造。"""
    if not uid:
        return ""
    uid = str(uid).strip()
    with _lock:
        data = _load_user(uid)
    if not data:
        return ""

    name = data.get("name", uid)
    profile_text = get_user_profile_summary(uid)
    related = recall(uid, query=current_message, limit=max_items) if current_message else []
    habits = summarize_habits(uid, limit=6)
    recent = recall_recent(uid, days=14, limit=6)

    lines = [
        f"【当前记忆对象】{name}(QQ:{uid})",
        "【记忆使用规则】只能使用这个 QQ 对应的记忆，不可以混入其他人的信息。",
        "【防幻觉规则】没有明确记忆证据就不要当事实说；不确定时只能说记不清、没聊到或不知道。",
    ]
    if profile_text:
        lines.append(profile_text)
    if habits:
        lines.append("【已知习惯/偏好】")
        lines.extend([f"  · {h[:100]}" for h in habits])
    if related:
        lines.append("【与当前消息最相关的记忆证据】")
        for r in related[:max_items]:
            content = (r.get("content", "") or "").strip()
            if not content:
                continue
            created = r.get("created_at", "") or r.get("time", "") or r.get("date", "")
            src = r.get("_source_type", "memory")
            lines.append(f"  · [{src}|{created[:10]}] {content[:120]}")
    if recent:
        lines.append("【近14天记忆】")
        for r in recent[:6]:
            content = (r.get("content", "") or r.get("summary", "") or "").strip()
            created = r.get("created_at", "") or r.get("time", "") or r.get("date", "")
            if content:
                lines.append(f"  · [{created[:10]}] {content[:100]}")
    return "\n".join(lines)


def answer_memory_question(uid: str, query: str) -> str:
    """面向问答的严格记忆回答底稿，优先避免串人和编造。"""
    if not uid or not query:
        return ""
    uid = str(uid).strip()
    query = query.strip()
    if not query:
        return ""

    q = query.lower()

    # 跨用户问答：今天聊过谁 / 别人有哪些习惯 / 谁提到过什么
    if any(k in query for k in ["今天和哪些人聊过", "今天和谁聊过", "今天都和谁聊了", "今天聊过谁"]):
        users = []
        with _lock:
            for other_uid, name in get_all_known_users().items():
                data = _load_user(other_uid)
                if not data:
                    continue
                last_seen = (data.get("last_seen", "") or "")[:10]
                if last_seen == _today_str():
                    users.append(f"- {name}(QQ:{other_uid})")
        if not users:
            return "今天我还没有找到明确的跨用户聊天记录，不能乱报名字。"
        return "今天有明确互动记录的人是：\n" + "\n".join(users[:20])

    if any(k in query for k in ["别人有哪些习惯", "其他人有哪些习惯", "大家都有什么习惯"]):
        rows = []
        with _lock:
            for other_uid, name in get_all_known_users().items():
                habits = summarize_habits(other_uid, limit=4)
                if habits:
                    rows.append(f"- {name}(QQ:{other_uid})：" + "；".join(habits[:3]))
        if not rows:
            return "我现在没有找到足够明确的其他人习惯记录，不能乱说。"
        return "目前能明确回忆到的他人习惯/偏好有：\n" + "\n".join(rows[:12])

    mention_match = re.search(r"谁.*提到过(.+)|谁.*说过(.+)|谁聊过(.+)", query)
    if mention_match:
        keyword = next((g.strip(" ？?。！，,；;：:") for g in mention_match.groups() if g), "")
        if keyword:
            hits = who_mentioned(keyword)
            if not hits:
                return f"我现在没有找到谁明确提到过“{keyword}”的记忆证据。"
            lines = [f"提到过“{keyword}”的人有："]
            for item in hits[:10]:
                samples = "；".join(item.get("samples", [])[:2])
                lines.append(f"- {item.get('name', item.get('uid', '未知'))}(QQ:{item.get('uid', '')})：{samples}")
            lines.append("只能基于这些证据回答；没证据的不要补充。")
            return "\n".join(lines)

    time_info = parse_time_range_from_text(query)
    if time_info.get("start_date") and time_info.get("end_date"):
        items = recall_by_time_range(
            uid,
            time_info["start_date"],
            time_info["end_date"],
            limit=12,
            query=query,
        )
    elif any(k in q for k in ["习惯", "爱好", "喜欢", "不喜欢", "平时", "通常"]):
        habits = summarize_habits(uid, limit=10)
        if not habits:
            return "关于这个人的习惯/偏好，目前没有足够明确的记忆，不能乱说。"
        return "关于这个人的习惯/偏好，你能确定的是：\n" + "\n".join(f"- {h}" for h in habits)
    elif "最近" in query:
        items = recall_recent(uid, days=7, limit=12)
    else:
        items = recall(uid, query=query, limit=10)

    if not items:
        return "这件事我现在没有找到明确记忆，不能当成事实回答。"

    lines = ["以下内容是当前这个人的记忆证据："]
    for r in items[:10]:
        content = (r.get("content", "") or r.get("summary", "") or "").strip()
        created = r.get("created_at", "") or r.get("time", "") or r.get("date", "")
        src = r.get("_source_type", r.get("category", "memory"))
        if content:
            lines.append(f"- [{src}|{created[:10]}] {content[:120]}")
    lines.append("只能基于这些证据回答；没有证据的部分不要补充。")
    return "\n".join(lines)


def answer_cross_user_question(query: str) -> str:
    """跨用户问答入口，供后续扩展或 handlers 定向调用。"""
    if not query:
        return ""
    return answer_memory_question("cross_user", query)




def search_across_users(query: str, limit: int = 20) -> List[dict]:
    """
    跨所有用户搜索记忆
    "我和谁聊过 XXX" → 返回所有相关记忆并标注 uid
    """
    all_results = []

    users = get_all_known_users()

    with _lock:
        for uid, name in users.items():
            data = _load_user(uid)
            if not data:
                continue

            for source_key in ["facts", "long_term", "conversation_summaries"]:
                for m in data.get(source_key, []):
                    content = m.get("content") or m.get("summary", "")
                    if not content:
                        continue

                    score = _relevance_score(query, {
                        "content": content,
                        "keywords": m.get("keywords", []),
                        "importance": m.get("importance", 0.5),
                        "created_at": m.get("created_at") or m.get("time", ""),
                        "recall_count": m.get("recall_count", 0),
                    })

                    if score > 0.15:
                        all_results.append({
                            "uid": uid,
                            "name": name,
                            "content": content,
                            "score": score,
                            "source": source_key,
                            "time": m.get("created_at") or m.get("time", ""),
                        })

    all_results.sort(key=lambda x: x["score"], reverse=True)
    return all_results[:limit]


def who_mentioned(keyword: str) -> List[dict]:
    """
    查找谁提到过某个关键词
    返回 [{"uid": ..., "name": ..., "count": ..., "samples": [...]}]
    """
    users = get_all_known_users()
    results = []

    with _lock:
        for uid, name in users.items():
            data = _load_user(uid)
            if not data:
                continue

            mentions = []
            for source_key in ["facts", "long_term", "short_term"]:
                for m in data.get(source_key, []):
                    content = m.get("content", "")
                    if keyword in content:
                        mentions.append(content[:80])

            for s in data.get("conversation_summaries", []):
                if keyword in s.get("summary", "") or keyword in s.get("topic", ""):
                    mentions.append(s.get("summary", "")[:80])

            if mentions:
                results.append({
                    "uid": uid,
                    "name": name,
                    "count": len(mentions),
                    "samples": mentions[:5],
                })

    results.sort(key=lambda x: x["count"], reverse=True)
    return results


def compare_users(uid1: str, uid2: str) -> dict:
    """
    对比两位用户的记忆数据
    找出共同点（兴趣、话题等）和差异
    """
    with _lock:
        d1 = _load_user(str(uid1).strip())
        d2 = _load_user(str(uid2).strip())

    if not d1 or not d2:
        return {"error": "用户不存在"}

    p1 = d1.get("profile", {})
    p2 = d2.get("profile", {})

    interests1 = set(p1.get("interests", []))
    interests2 = set(p2.get("interests", []))

    topics1 = set(d1.get("topic_index", {}).keys())
    topics2 = set(d2.get("topic_index", {}).keys())

    # 共同记忆
    shared = get_shared_memories(uid1, uid2)

    return {
        "user1": {"uid": uid1, "name": d1.get("name", uid1)},
        "user2": {"uid": uid2, "name": d2.get("name", uid2)},
        "common_interests": list(interests1 & interests2),
        "common_topics": list(topics1 & topics2),
        "unique_interests_1": list(interests1 - interests2),
        "unique_interests_2": list(interests2 - interests1),
        "shared_memories_count": len(shared),
        "shared_memories_preview": [m.get("content", "")[:60] for m in shared[:5]],
    }


# ╔═══════════════════════════════════════════╗
# ║         第九部分 · 记忆归纳与维护            ║
# ╚═══════════════════════════════════════════╝

def _consolidate_short_term(data: dict):
    """
    短期记忆归纳：
    1. 提取重要内容提升为长期记忆
    2. 生成对话摘要
    3. 清理过旧的短期记忆
    """
    short = data.get("short_term", [])
    if len(short) < SUMMARY_TRIGGER_COUNT:
        return

    # 把最旧的一半归纳掉
    cutoff = len(short) // 2
    to_process = short[:cutoff]
    data["short_term"] = short[cutoff:]

    # 分析这批消息
    user_msgs = [m for m in to_process if m.get("role") == "user"]
    bot_msgs  = [m for m in to_process if m.get("role") == "bot"]

    if not user_msgs:
        return

    # 提取高信息量的消息 → 长期记忆
    for msg in user_msgs:
        content = msg.get("content", "")
        if len(content) > 15:   # 较长的消息可能包含有用信息
            # 判断重要度
            imp = _estimate_importance(content)
            if imp >= 0.4:
                add_long_term_memory(
                    data["uid"], content,
                    category="general",
                    importance=imp,
                    source="user_said",
                    context=f"对话时间: {msg.get('time', '')}"
                )

    # 生成微摘要
    all_contents = [m.get("content", "") for m in to_process]
    combined = " | ".join(all_contents[-10:])
    if combined:
        # 提取话题关键词作为 topic
        kw = _extract_keywords(combined)
        topic = "、".join(kw[:3]) if kw else "日常对话"

        summary_text = f"[{to_process[0].get('time', '')[:10]}] " + \
                       " → ".join([m.get("content", "")[:30] for m in to_process[:6]])

        add_conversation_summary(
            data["uid"],
            topic=topic,
            summary=summary_text,
            message_count=len(to_process),
        )

    log.info(f"[记忆] 归纳短期记忆 [{data['uid']}]: {len(to_process)}条 → 长期+摘要")


def _auto_micro_summary(data: dict):
    """每 SUMMARY_TRIGGER_COUNT 条消息，做一次小总结"""
    short = data.get("short_term", [])
    recent = short[-SUMMARY_TRIGGER_COUNT:]
    if not recent:
        return

    user_msgs = [m.get("content", "") for m in recent if m.get("role") == "user"]
    if not user_msgs:
        return

    combined = " ".join(user_msgs)
    kw = _extract_keywords(combined)

    # 更新话题索引
    ti = data.setdefault("topic_index", {})
    for k in kw[:5]:
        if len(k) >= 2:
            if k not in ti:
                ti[k] = {"count": 0, "last": "", "keywords": []}
            ti[k]["count"] += 1
            ti[k]["last"] = _today_str()


def _estimate_importance(text: str) -> float:
    """
    启发式评估消息重要度
    关键词命中加分
    """
    if not text:
        return 0.0

    score = 0.3   # 基础分

    # 长度加分
    if len(text) > 30:
        score += 0.1
    if len(text) > 80:
        score += 0.1

    # 包含个人信息
    personal_keywords = [
        "我叫", "我是", "我的名字", "我住", "我在", "我喜欢", "我讨厌",
        "我的工作", "我的生日", "我今年", "我家", "我养", "我有",
        "我男朋友", "我女朋友", "我老公", "我老婆", "我爸", "我妈",
        "我最", "我觉得", "我希望", "我梦想", "我害怕",
        "生日", "纪念日", "周年", "毕业", "结婚", "分手",
    ]
    for kw in personal_keywords:
        if kw in text:
            score += 0.15

    # 情感强烈
    emotional_keywords = [
        "开心", "难过", "伤心", "生气", "愤怒", "感动", "谢谢",
        "爱你", "想你", "抱歉", "对不起", "好感动", "崩溃",
        "太好了", "真的吗", "不可能", "天啊", "我靠",
        "哭了", "笑死", "好难过", "好开心", "好气啊",
    ]
    for kw in emotional_keywords:
        if kw in text:
            score += 0.1

    # 请求记住
    remember_keywords = ["记住", "别忘了", "记得", "提醒我", "要记得"]
    for kw in remember_keywords:
        if kw in text:
            score += 0.25

    return min(1.0, round(score, 3))


def _boost_memory_recall(uid: str, memory: dict):
    """
    回忆强化：每次被检索到的记忆，重要度微增
    实现 "越想越牢" 的效果
    """
    mem_id = memory.get("id")
    if not mem_id:
        return

    data = _load_user(uid)
    if not data:
        return

    for source_key in ["facts", "long_term"]:
        for m in data.get(source_key, []):
            if m.get("id") == mem_id:
                m["recall_count"] = m.get("recall_count", 0) + 1
                m["last_recalled"] = _now_str()
                m["importance"] = min(1.0,
                    m.get("importance", 0.5) + RECALL_BOOST)
                _save_user(data)
                return


def _update_relationship_level(rel: dict):
    """根据亲密度自动更新关系等级"""
    closeness = rel.get("closeness", 0)
    if closeness >= 80:
        rel["level"] = "bestie"
    elif closeness >= 55:
        rel["level"] = "close_friend"
    elif closeness >= 30:
        rel["level"] = "friend"
    elif closeness >= 10:
        rel["level"] = "acquaintance"
    else:
        rel["level"] = "stranger"


def maintain(full: bool = False):
    """
    记忆维护（建议每天或每小时跑一次）
    - 重要度衰减
    - 清理低重要度记忆
    - 更新索引
    """
    users = get_all_known_users()
    cleaned_total = 0

    with _lock:
        for uid in users:
            data = _load_user(uid)
            if not data:
                continue

            changed = False

            # 长期记忆衰减（仅在开关启用时执行）
            if MEMORY_DECAY_ENABLED:
                lt = data.get("long_term", [])
                surviving = []
                for m in lt:
                    if m.get("pinned"):
                        surviving.append(m)
                        continue

                    days = _days_since(m.get("last_recalled") or m.get("created_at", ""))
                    if days > IMPORTANCE_DECAY_DAYS:
                        decay = (days - IMPORTANCE_DECAY_DAYS) * 0.002
                        m["importance"] = max(0.0, m.get("importance", 0.5) - decay)

                    if m.get("importance", 0) >= MIN_IMPORTANCE_TO_KEEP:
                        surviving.append(m)
                    else:
                        cleaned_total += 1
                        changed = True

                if len(surviving) != len(lt):
                    data["long_term"] = surviving
                    changed = True

            # 清理过旧的短期记忆（超过 7 天）
            short = data.get("short_term", [])
            fresh = [m for m in short if _days_since(m.get("time", "")) <= 7]
            if len(fresh) != len(short):
                # 归纳旧的短期记忆再删
                old = [m for m in short if _days_since(m.get("time", "")) > 7]
                if old:
                    _consolidate_old_short_term(data, old)
                data["short_term"] = fresh
                changed = True

            # 全面维护时做更多
            if full:
                # 清理重复事实
                _deduplicate_facts(data)
                changed = True

            if changed:
                _save_user(data)

    if cleaned_total:
        log.info(f"[记忆] 维护完成，清理 {cleaned_total} 条衰减记忆")


def _consolidate_old_short_term(data: dict, old_messages: List[dict]):
    """将过期的短期记忆归纳后丢弃"""
    user_msgs = [m for m in old_messages if m.get("role") == "user"]
    if not user_msgs:
        return

    for msg in user_msgs:
        content = msg.get("content", "")
        imp = _estimate_importance(content)
        if imp >= 0.5:
            add_long_term_memory(
                data["uid"], content,
                category="general", importance=imp,
                source="user_said",
                context=f"归纳自短期记忆 {msg.get('time', '')}",
            )


def _deduplicate_facts(data: dict):
    """去重事实库"""
    facts = data.get("facts", [])
    if len(facts) <= 1:
        return

    unique = []
    seen_kw_sets = []

    for f in sorted(facts, key=lambda x: x.get("importance", 0), reverse=True):
        f_kw = set(f.get("keywords", []))
        is_dup = False
        for seen in seen_kw_sets:
            if f_kw and seen:
                overlap = len(f_kw & seen) / len(f_kw | seen)
                if overlap > 0.6:
                    is_dup = True
                    break
        if not is_dup:
            unique.append(f)
            seen_kw_sets.append(f_kw)

    data["facts"] = unique


# ╔═══════════════════════════════════════════╗
# ║       第九点五部分 · LLM 用户记忆整理           ║
# ╚═══════════════════════════════════════════╝

_USER_CONSOLIDATE_THRESHOLD = 20
_USER_CONSOLIDATE_HOURS = 3

_USER_CONSOLIDATE_PROMPT = """你正在为一位用户整理他的个人记忆档案。档案会被用于让AI助手（小安）更好地记住和了解这位用户。

以下是自动提取的原始记忆条目。有些是噪音，有些重复或相似，你需要整理归纳。

原始条目：
{raw_entries}

请你完成以下整理：

1. **过滤噪音**：删除明显是对话碎片、应酬话、"嗯""好""知道了"这种无信息量的条目

2. **归类整理**：

【身份信息】
（姓名、称呼、年龄、性别、所在地、职业等基本信息）

【性格画像】
（从对话中总结出来的性格特征、交流风格、情绪倾向）

【兴趣爱好】
（明确表达过的兴趣爱好，按时间标注首次提及时间）

【偏好与习惯】
（喜欢的/不喜欢的、日常习惯、作息等）

【重要经历】
（按时间线排列的生活事件、成就、转折点）

【近期关注】
（最近在忙什么、担心什么、聊得最多的话题）

【人际关系】
（提到过的重要关系：家人、伴侣、朋友等）

【待跟进事项】
（还没完成的事、需要提醒的事）

3. **写一段"用户概况"**：第三人称，80-120字。

重要：只使用原始条目中的信息，不要编造。噪音条目直接忽略。"""


def should_trigger_user_consolidation(uid: str) -> bool:
    """判断是否应触发该用户的记忆整理。"""
    try:
        data = _load_user(str(uid).strip())
        if not data:
            return False
        meta = data.get("consolidation_meta", {})
        entries_since = meta.get("entries_since_last", 0)
        if entries_since >= _USER_CONSOLIDATE_THRESHOLD:
            return True
        last_cons = meta.get("last_consolidation_at")
        if last_cons and entries_since > 5:
            try:
                from datetime import datetime
                last_dt = datetime.strptime(last_cons, "%Y-%m-%d %H:%M:%S")
                hours = (datetime.now() - last_dt).total_seconds() / 3600
                if hours >= _USER_CONSOLIDATE_HOURS:
                    return True
            except (ValueError, TypeError):
                pass
        if entries_since > 5 and last_cons is None:
            return True
        return False
    except Exception:
        return False


def _increment_user_consolidation_counter(uid: str, count: int = 1):
    """增加用户整理计数器。"""
    try:
        data = _load_user(str(uid).strip())
        if not data:
            return
        meta = data.setdefault("consolidation_meta", {})
        meta["entries_since_last"] = meta.get("entries_since_last", 0) + count
        _save_user(data)
    except Exception:
        pass


async def consolidate_user_memory(uid: str) -> bool:
    """调用 LLM 整理用户记忆，生成结构化档案。异步，失败静默。"""
    try:
        from .config import ds_client, DEEPSEEK_MODEL

        data = _load_user(str(uid).strip())
        if not data:
            return False

        # 收集所有条目
        entries = []
        for source in ("facts", "long_term"):
            for e in data.get(source, []):
                if e.get("superseded") or not e.get("content"):
                    continue
                entries.append(e)

        if len(entries) < 8:
            return False  # 太少不值得整理

        # 构建原始文本
        raw_lines = []
        for e in entries:
            cat = e.get("category", "general")
            content = e.get("content", "")
            created = e.get("created_at", "") or ""
            raw_lines.append(f"[{cat}] [{created[:16]}] {content}")

        raw_text = "\n".join(raw_lines)
        if len(raw_text) > 8000:
            raw_text = raw_text[:8000] + "\n...(截断)"

        r = await asyncio.wait_for(
            ds_client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[{
                    "role": "user",
                    "content": _USER_CONSOLIDATE_PROMPT.format(raw_entries=raw_text)
                }],
                max_tokens=1500,
                temperature=0.2,
            ),
            timeout=25.0,
        )

        narrative = (r.choices[0].message.content or "").strip()
        if not narrative or len(narrative) < 50:
            return False

        # 提取摘要
        identity_summary = ""
        id_match = re.search(
            r'【身份信息】\s*\n?(.*?)(?=【|$)', narrative, re.DOTALL
        )
        if id_match:
            identity_summary = id_match.group(1).strip()[:400]

        # 提取时间线
        timeline = []
        date_pattern = re.compile(
            r'[\[（(](\d{4}-\d{2}-\d{2}|\d{2}-\d{2})[\]）)]\s*(.{5,80}?)(?:[。！\n]|$)'
        )
        for m in date_pattern.finditer(narrative):
            timeline.append({
                "date": m.group(1),
                "event": m.group(2).strip()[:100],
            })

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        data["consolidated_profile"] = {
            "generated_at": now_str,
            "raw_entry_count": len(entries),
            "narrative": narrative,
            "identity_summary": identity_summary,
            "timeline": timeline[:30],
        }
        meta = data.setdefault("consolidation_meta", {})
        meta["last_consolidation_at"] = now_str
        meta["entries_since_last"] = 0
        meta["total_consolidations"] = meta.get("total_consolidations", 0) + 1

        _save_user(data)
        log.info(
            f"[用户记忆整理] uid={uid}: {len(entries)}条 → "
            f"{len(timeline)}个时间线, narrative {len(narrative)}字"
        )
        return True

    except asyncio.TimeoutError:
        log.debug(f"[用户记忆整理] uid={uid}: 超时")
        return False
    except Exception as e:
        log.debug(f"[用户记忆整理] uid={uid}: {type(e).__name__}: {e}")
        return False


def get_user_consolidated_narrative(uid: str) -> Optional[str]:
    """获取用户整理档案叙事文本。"""
    try:
        data = _load_user(str(uid).strip())
        if not data:
            return None
        return data.get("consolidated_profile", {}).get("narrative") or None
    except Exception:
        return None


# ╔═══════════════════════════════════════════╗
# ║         第十部分 · 高级查询接口              ║
# ╚═══════════════════════════════════════════╝

def get_all_topics(uid: str) -> Dict[str, dict]:
    """获取和某个用户聊过的所有话题"""
    with _lock:
        data = _load_user(str(uid).strip())
        if not data:
            return {}
        return data.get("topic_index", {})


def get_emotional_history(uid: str, limit: int = 30) -> List[dict]:
    """获取某个用户的情绪历史"""
    with _lock:
        data = _load_user(str(uid).strip())
        if not data:
            return []
        return data.get("emotional_log", [])[-limit:]


def get_relationship_info(uid: str) -> dict:
    """获取与某个用户的关系信息"""
    with _lock:
        data = _load_user(str(uid).strip())
        if not data:
            return {}
        return data.get("relationship", {})


def get_user_facts(uid: str, limit: int = 20) -> List[dict]:
    """获取某个用户的事实列表（按重要度排序）"""
    with _lock:
        data = _load_user(str(uid).strip())
        if not data:
            return []
        facts = data.get("facts", [])
        return sorted(facts, key=lambda x: x.get("importance", 0), reverse=True)[:limit]


def get_chat_stats(uid: str) -> dict:
    """获取聊天统计"""
    with _lock:
        data = _load_user(str(uid).strip())
        if not data:
            return {}
        return {
            "total_messages": data.get("total_messages", 0),
            "first_seen": data.get("first_seen", ""),
            "last_seen": data.get("last_seen", ""),
            "stats": data.get("stats", {}),
            "relationship": data.get("relationship", {}),
        }


def search_user_memory(uid: str, keyword: str,
                       limit: int = 15) -> List[dict]:
    """精确关键词搜索某用户的所有记忆"""
    if not uid or not keyword:
        return []
    uid = str(uid).strip()

    with _lock:
        data = _load_user(uid)
        if not data:
            return []

        results = []

        for source_key in ["facts", "long_term", "short_term"]:
            for m in data.get(source_key, []):
                content = m.get("content", "")
                if keyword in content or keyword in " ".join(m.get("keywords", [])):
                    results.append({
                        "source": source_key,
                        "content": content,
                        "time": m.get("created_at") or m.get("time", ""),
                        "importance": m.get("importance", 0),
                    })

        for s in data.get("conversation_summaries", []):
            text = s.get("summary", "") + " " + s.get("topic", "")
            if keyword in text:
                results.append({
                    "source": "summary",
                    "content": s.get("summary", ""),
                    "time": s.get("time", ""),
                    "importance": 0.5,
                    "topic": s.get("topic", ""),
                })

        results.sort(key=lambda x: x.get("time", ""), reverse=True)
        return results[:limit]


def forget_user(uid: str, confirm: bool = False) -> bool:
    """
    遗忘一个用户（删除其所有记忆）
    需要 confirm=True 二次确认
    """
    if not confirm:
        log.warning("[记忆] forget_user 需要 confirm=True")
        return False

    uid = str(uid).strip()
    fp = _user_filepath(uid)

    with _lock:
        # 删除用户文件
        if os.path.exists(fp):
            os.remove(fp)

        # 从索引移除
        idx = _load_index()
        idx.get("users", {}).pop(uid, None)
        _save_index(idx)

        # 清理共同记忆中该用户
        shared = _load_json(MEM_SHARED_FILE, {"memories": []})
        shared["memories"] = [
            m for m in shared.get("memories", [])
            if uid not in m.get("participants", [])
        ]
        _save_json(MEM_SHARED_FILE, shared)

    log.info(f"[记忆-DELETE] uid={uid} | 已遗忘用户全部记忆")
    return True


_GENERIC_DELETE_KEYWORDS = frozenset({
    "我", "的", "是", "不", "了", "在", "有", "他", "她", "它",
    "和", "就", "也", "都", "要", "会", "可", "以", "能",
    "这", "那", "吗", "呢", "吧", "啊", "哦", "嗯", "哈",
})


def forget_specific(uid: str, keyword: str, confirm: bool = False) -> int:
    """
    定向遗忘：删除某用户记忆中包含关键词的条目。
    需要 confirm=True 确认，且关键词不能太短/太通用。
    返回删除条数。
    """
    if not confirm:
        log.warning(f"[记忆-DELETE] uid={uid} 遗忘请求未确认 keyword={keyword}")
        return -1
    if not keyword or len(keyword.strip()) < 2:
        return 0
    if keyword.strip() in _GENERIC_DELETE_KEYWORDS:
        log.warning(f"[记忆-DELETE] uid={uid} 拒绝通用关键词 keyword={keyword}")
        return 0
    uid = str(uid).strip()
    count = 0

    with _lock:
        data = _load_user(uid)
        if not data:
            return 0

        for source_key in ["facts", "long_term", "short_term"]:
            original = data.get(source_key, [])
            filtered = [m for m in original if keyword not in m.get("content", "")]
            count += len(original) - len(filtered)
            data[source_key] = filtered

        cs = data.get("conversation_summaries", [])
        filtered_cs = [s for s in cs
                       if keyword not in s.get("summary", "")
                       and keyword not in s.get("topic", "")]
        count += len(cs) - len(filtered_cs)
        data["conversation_summaries"] = filtered_cs

        if count > 0:
            _save_user(data)
            log.info(f"[记忆-DELETE] uid={uid} | keyword={keyword} | deleted={count}条")

    return count


# ╔═══════════════════════════════════════════╗
# ║         第十一部分 · 便捷入口汇总            ║
# ╚═══════════════════════════════════════════╝

# 对外暴露的主要 API 一览：
#
# 【初始化】
#   init()                              系统初始化
#
# 【写入】
#   record_message(uid, name, msg)      记录每一条消息
#   add_fact(uid, fact)                 添加事实
#   add_long_term_memory(uid, content)  添加长期记忆
#   add_conversation_summary(uid, ...)  添加对话摘要
#   log_emotion(uid, mood, trigger)     记录情绪
#   add_relationship_milestone(uid, ev) 记录里程碑
#   add_important_date(uid, date, lbl)  添加重要日期
#   update_profile(uid, **kwargs)       更新画像
#   add_shared_memory(content, [uids])  添加共同记忆
#
# 【读取】
#   recall(uid, query, limit)           综合检索
#   recall_about_topic(uid, topic)      按话题检索
#   recall_recent(uid, days)            最近 N 天
#   get_context_for_chat(uid, msg)      获取对话上下文（给LLM用）
#   get_user_profile_summary(uid)       用户画像摘要
#   get_user_facts(uid)                 事实列表
#   get_all_topics(uid)                 话题列表
#   get_emotional_history(uid)          情绪历史
#   get_relationship_info(uid)          关系信息
#   get_chat_stats(uid)                 聊天统计
#   search_user_memory(uid, keyword)    精确搜索
#
# 【跨用户】
#   search_across_users(query)          全局搜索
#   who_mentioned(keyword)              谁提到过 XX
#   compare_users(uid1, uid2)           对比两人
#   get_shared_memories(uid, uid2)      共同记忆
#   get_all_known_users()               所有用户列表
#
# 【维护】
#   maintain(full=False)                日常维护
#   forget_user(uid, confirm=True)      遗忘用户
#   forget_specific(uid, keyword)       定向遗忘
# ╔═══════════════════════════════════════════╗
# ║        兼容旧接口（其他文件依赖这些名字）     ║
# ╚═══════════════════════════════════════════╝

# 旧锁 → 新锁
_mem_lock = _lock

# 旧的文本相似度
_text_similarity = _char_similarity

# mem_cleanup → maintain
def mem_cleanup():
    maintain(full=False)

# _ml → 加载旧格式（聚合所有用户）
def _ml() -> dict:
    with _lock:
        idx = _load_index()
        users_data = {}
        for uid in idx.get("users", {}):
            udata = _load_user(uid)
            if udata:
                # 转成旧格式
                users_data[uid] = {
                    "name": udata.get("name", uid),
                    "facts": [
                        {"content": f.get("content", ""),
                         "category": f.get("category", "general"),
                         "importance": int(f.get("importance", 0.5) * 10),
                         "last_confirmed": f.get("last_recalled", ""),
                         "confirmed_count": f.get("recall_count", 1)}
                        for f in udata.get("facts", [])
                    ],
                    "profile": udata.get("profile", {}),
                    "relationship": {
                        "level": udata.get("relationship", {}).get("level", "stranger"),
                        "interaction_count": udata.get("total_messages", 0),
                        "first_seen": udata.get("first_seen", ""),
                        "last_seen": udata.get("last_seen", ""),
                        "private_chat_count": 0,
                        "poke_count": 0,
                        "consecutive_days": 0,
                        "last_active_date": "",
                        "trust_score": int(udata.get("relationship", {}).get("trust", 0)),
                        "emotional_bond": int(udata.get("relationship", {}).get("closeness", 0)),
                    },
                    "recent_topics": [],
                }
        return {"users": users_data}

# _ms → 保存（兼容用，实际不做什么）
def _ms(d: dict):
    pass

# _load_mem_unlocked / _save_mem_unlocked（给 relationship.py 等用）
def _load_mem_unlocked() -> dict:
    return _ml()

def _save_mem_unlocked(d: dict):
    """将旧格式兼容层的变更写回新版用户文件。

    只 patch relationship / recent_topics / profile.interests 等必要字段，
    不覆盖整个用户文件，不丢失已有 facts / long_term / summary 等记忆数据。
    写入失败只记日志，不影响调用方。
    """
    users = d.get("users", {})
    if not users:
        return

    for uid, u in users.items():
        if not isinstance(u, dict):
            continue
        try:
            data = _load_user(uid)
            if not data:
                continue

            rel_old = u.get("relationship", {})
            if rel_old:
                rel_new = data.setdefault("relationship", {})
                if "level" in rel_old:
                    rel_new["level"] = rel_old["level"]
                if "trust_score" in rel_old:
                    rel_new["trust"] = float(rel_old["trust_score"])
                if "emotional_bond" in rel_old:
                    rel_new["closeness"] = float(rel_old["emotional_bond"])
                for key in ("interaction_count", "poke_count",
                           "consecutive_days", "last_active_date",
                           "private_chat_count"):
                    if key in rel_old:
                        rel_new[key] = rel_old[key]
                if "last_seen" in rel_old:
                    data["last_seen"] = rel_old["last_seen"]

            old_interests = u.get("profile", {}).get("interests", [])
            if old_interests:
                profile = data.setdefault("profile", {})
                existing = profile.get("interests", [])
                if isinstance(existing, list):
                    profile["interests"] = list(dict.fromkeys(
                        old_interests + existing
                    ))

            old_topics = u.get("recent_topics", [])
            if old_topics:
                data["recent_topics"] = old_topics[-20:]

            _save_user(data)
        except Exception as e:
            log.warning(f"[记忆] _save_mem_unlocked 保存 {uid} 失败: {e}")


# _ensure_user_unlocked（兼容旧调用）
def _ensure_user_unlocked(d: dict, uid: str, name: str = "") -> dict:
    """确保用户在记忆系统中存在，返回旧格式用户数据。

    修复：将 _ml() 重建的最新数据同步回传入的 d，
    避免调用方后续修改 u 后保存 d 时数据丢失。
    """
    uid = str(uid).strip()
    _get_or_create_user(uid, name)
    result = _ml()
    user_data = result.get("users", {}).get(uid, {})
    if user_data and "users" in d:
        d["users"][uid] = user_data
    return user_data

# mem_add → add_fact
def mem_add(uid: str, name: str, cat: str, fact: str,
            importance: int = 5, context: str = ""):
    uid = str(uid).strip()
    _get_or_create_user(uid, name)
    add_fact(uid, fact, category=cat, importance=importance / 10.0,
             source="observed")

# mem_del → forget_specific
def mem_del(uid: str, kw: str):
    forget_specific(uid, kw, confirm=True)

# mem_get → 获取用户记忆文本
def mem_get(uid: str) -> str:
    uid = str(uid).strip()
    with _lock:
        data = _load_user(uid)
        if not data:
            return ""
        facts = data.get("facts", [])
        if not facts:
            return ""
        name = data.get("name", uid)
        sorted_facts = sorted(facts, key=lambda f: -f.get("importance", 0.5))
        lines = []
        for f in sorted_facts:
            imp = f.get("importance", 0.5)
            mark = "⭐" if imp >= 0.8 else ""
            lines.append(f"  · [{f.get('category', '?')}] {f.get('content', '')} {mark}")
        return f"关于{name}你记得：\n" + "\n".join(lines)

# mem_get_relevant → recall
def mem_get_relevant(uid: str, query: str, top_k: int = 4) -> str:
    uid = str(uid).strip()
    results = recall(uid, query=query, limit=top_k)
    if not results:
        return ""
    with _lock:
        data = _load_user(uid)
    name = data.get("name", uid) if data else uid
    lines = [f"  · {r.get('content', '')[:100]}" for r in results if r.get("content")]
    if not lines:
        return ""
    return f"你记得关于{name}的相关信息：\n" + "\n".join(lines)

# mem_overview → 概览
def mem_overview() -> str:
    users = get_all_known_users()
    if not users:
        return ""
    parts = []
    with _lock:
        for uid, name in users.items():
            data = _load_user(uid)
            if not data:
                continue
            n = len(data.get("facts", []))
            rel = data.get("relationship", {}).get("level", "?")
            if n or data.get("total_messages", 0) > 0:
                parts.append(f"{name}({rel},{n}条)")
    return "已记住的人: " + "、".join(parts) if parts else ""