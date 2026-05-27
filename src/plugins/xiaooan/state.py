"""小安运行时状态（全局共享变量）"""

import asyncio
import threading
import collections
from datetime import datetime
from typing import Dict

from .config import MAX_CONTEXT

# ═══════════════ 上下文 ═══════════════
group_ctx = collections.defaultdict(lambda: collections.deque(maxlen=30))
user_ctx = collections.defaultdict(lambda: collections.deque(maxlen=MAX_CONTEXT))
last_interaction: Dict[str, float] = {}

# ═══════════════ 消息队列（debounce） ═══════════════
msg_q = collections.defaultdict(list)
q_meta: dict = {}
q_ts: dict = {}

# asyncio.Lock 按需创建，线程安全
_q_locks_dict: dict = {}
_s_locks_dict: dict = {}
_locks_mutex = threading.Lock()


def get_q_lock(uid: int) -> asyncio.Lock:
    with _locks_mutex:
        if uid not in _q_locks_dict:
            _q_locks_dict[uid] = asyncio.Lock()
        return _q_locks_dict[uid]


def get_s_lock(sid: str) -> asyncio.Lock:
    with _locks_mutex:
        if sid not in _s_locks_dict:
            _s_locks_dict[sid] = asyncio.Lock()
        return _s_locks_dict[sid]


# Per-group processing lock: 同一群同时只处理一条消息，防止并发乱序
_group_proc_locks: dict = {}

def get_group_proc_lock(gid: int) -> asyncio.Lock:
    with _locks_mutex:
        if gid not in _group_proc_locks:
            _group_proc_locks[gid] = asyncio.Lock()
        return _group_proc_locks[gid]


# ═══════════════ 活跃 & 行为状态 ═══════════════
active: dict = {}
poke_counter = collections.defaultdict(lambda: {"count": 0, "last": 0})
daily_mood = {"date": "", "mood": "", "style": ""}
group_modes: dict = {}
cold_signals = collections.defaultdict(int)
consecutive_questions = collections.defaultdict(int)

# ═══════════════ 反重复 ═══════════════
recent_replies = collections.defaultdict(lambda: collections.deque(maxlen=8))

# ═══════════════ TTS 语音模式 ═══════════════
voice_off: set = set()  # 主动关闭了语音回复的用户 uid (str)，默认全员开启

# ═══════════════ 统计 ═══════════════
stats = {
    "total_msgs": 0,
    "total_replies": 0,
    "img_sends": 0,
    "errors": 0,
    "silences": 0,
    "think_calls": 0,
    "started_at": datetime.now().isoformat(),
}

# ═══════════════ 自我记忆会话计数器 ═══════════════
session_reply_count = collections.defaultdict(int)

# ═══════════════ 多轮任务追踪 ═══════════════
# {uid: {"intent": "...", "slots": {...}, "expires": float, "turns": int}}
pending_intents: dict = {}
MAX_INTENT_TURNS = 5           # 最多等待轮数
INTENT_TTL = 600               # 意图超时(秒)