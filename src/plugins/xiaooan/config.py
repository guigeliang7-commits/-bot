"""小安核心配置 — 所有可调参数集中管理"""

import os
import re
from pathlib import Path
from openai import AsyncOpenAI

# ═══════════════ API 配置 ═══════════════
try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv())
except Exception:
    pass

SF_API_KEY = os.getenv("SILICONFLOW_API_KEY", "").strip()

sf_client = AsyncOpenAI(
    api_key=SF_API_KEY or "sk-UNSET",
    base_url="https://api.siliconflow.cn/v1"
)


def reload_api_key() -> bool:
    """在 .env 加载后重新读取 API Key 并重建 client。"""
    global SF_API_KEY, sf_client
    try:
        from dotenv import load_dotenv, find_dotenv
        load_dotenv(find_dotenv(), override=True)
    except Exception:
        pass
    key = os.getenv("SILICONFLOW_API_KEY", "").strip()
    if key and key != SF_API_KEY:
        SF_API_KEY = key
        sf_client = AsyncOpenAI(
            api_key=key,
            base_url="https://api.siliconflow.cn/v1"
        )
        return True
    return bool(SF_API_KEY)


# ═══════════════ 基础配置 ═══════════════
MASTER_ID = 2915272473
MASTER_IDS = {2915272473, 3340593371}
MASTER_NAMES = {2915272473: "桂阁", 3340593371: "灵"}
MASTER_ALIASES = {3340593371: "李松伦高达上的迪斯科米"}  # 群聊中灵可能用的昵称
SUPERUSERS = MASTER_IDS.copy()
DEBOUNCE = 1.5
BOT_NAME = "小安"

def is_master(user_id: int) -> bool:
    return user_id in MASTER_IDS

def is_superuser(user_id: int) -> bool:
    return user_id in SUPERUSERS

def get_master_name(user_id: int) -> str:
    return MASTER_NAMES.get(user_id, "主人")


# ═══════════════ 模型配置 ═══════════════
MODEL = "deepseek-ai/DeepSeek-V3.2"
MODEL_THINK = "deepseek-ai/DeepSeek-R1"
VMODEL = "Qwen/Qwen3-VL-32B-Instruct"
EMBEDDING_MODEL = "BAAI/bge-large-zh-v1.5"       # SiliconFlow 免费 embedding

# ── DeepSeek 官方 API（文字模型）──
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()

if DEEPSEEK_API_KEY:
    ds_client = AsyncOpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url="https://api.deepseek.com"
    )
    DEEPSEEK_MODEL = "deepseek-v4-flash"
    DEEPSEEK_MODEL_THINK = "deepseek-reasoner"
else:
    ds_client = sf_client
    DEEPSEEK_MODEL = MODEL
    DEEPSEEK_MODEL_THINK = MODEL_THINK
    GROUP_BRAIN_MODEL = "Qwen/Qwen2.5-7B-Instruct"  # 无 DeepSeek Key 时回退 SiliconFlow


# ═══════════════ 上下文 & 记忆 ═══════════════
MAX_CONTEXT = 50                      # 最大对话轮数
CONTEXT_TRIM_GAP = 1000               # 超过此间隔(秒)重置上下文
CONTEXT_COMPRESS_THRESHOLD = 20       # 超过此条数触发压缩
CONTEXT_COMPRESS_KEEP = 8             # 压缩时保留最近N条
API_HISTORY_MAX = 28                  # 实际发送给API的最大条数

# ── 记忆系统 ──
MEM_DIR = "memory_data"
MAX_SHORT_TERM = 80                   # 每用户短期记忆上限
MAX_LONG_TERM = 800                   # 每用户长期记忆上限
MAX_FACTS = 200                       # 每用户事实上限
MAX_CONVERSATION_SUMMARIES = 300      # 每用户对话摘要上限
MAX_SHARED_MEMORIES = 2000            # 共同记忆上限
MAX_EMOTIONAL_LOG = 200               # 每用户情感记录上限
SUMMARY_TRIGGER_COUNT = 8             # 短期记忆满几条触发归纳
IMPORTANCE_DECAY_DAYS = 60            # 重要度自然衰减周期(天)
RECALL_BOOST = 0.05                   # 每次被回忆重要度增加
MIN_IMPORTANCE_TO_KEEP = 0.08         # 低于此值的长期记忆可清理
CLOSENESS_PER_MSG = 0.15              # 每条消息增加的亲密度
CLOSENESS_MAX = 100.0
MEMORY_EMBEDDING_ENABLED = True       # 是否启用 embedding 语义检索

# ── Claude 记忆系统集成 ──
CLAUDE_MEMORY_ENABLED = True
CLAUDE_MEMORY_DIR = os.path.join(os.path.expanduser("~"), ".claude", "memory")
CLAUDE_SYNC_ON_STARTUP = True
CLAUDE_SYNC_ON_MESSAGE = True
CLAUDE_SYNC_MIN_IMPORTANCE = 0.6
CLAUDE_AUTO_SYNC_INTERVAL_HOURS = 6


# ═══════════════ 主动续聊 ═══════════════
PROACTIVE_PLAN = {
    "familiar": [(20 * 60, 1)],
    "close": [(15 * 60, 1), (45 * 60, 2)],
    "intimate": [(12 * 60, 1), (35 * 60, 2), (80 * 60, 3)],
    "special": [(10 * 60, 1), (30 * 60, 2), (70 * 60, 3)],
}
PROACTIVE_MAX_PER_DAY = 3             # 每日主动续聊上限
PROACTIVE_COOLDOWN = 0                # 主动续聊最小间隔(秒)
PROACTIVE_MAX_GAP = 4 * 3600          # 最大间隔(秒)，超过不再主动
PROACTIVE_QUIET_HOURS_START = 0       # 安静时段开始
PROACTIVE_QUIET_HOURS_END = 8         # 安静时段结束


# ═══════════════ 冷场分级 ═══════════════
COLD_TIER_1 = 1                       # 轻度冷场阈值（换话题/发图片）
COLD_TIER_2 = 3                       # 中度冷场阈值（问开放问题）
COLD_TIER_3 = 5                       # 重度冷场阈值（暂时沉默）
COLD_SILENT_CHANCE = 0.7              # 重度冷场时沉默概率
COLD_IMAGE_CHANCE = 0.35              # 轻度冷场时发图概率


# ═══════════════ 回复 & 发送 ═══════════════
RECENT_REPLIES_MAX = 8                # 保留最近回复条数（防重复）
ANTI_REPEAT_SIMILARITY = 0.7          # 重复检测字符相似度阈值
ANTI_REPEAT_BANNED_PHRASES = 3        # 动态禁用语数量（取最近N条开头）

# ── 拟人延迟 ──
HUMAN_DELAY_MIN = 0.2                 # 最小延迟(秒)
HUMAN_DELAY_MAX = 6.0                 # 最大延迟(秒)
BUBBLE_DELAY_MIN = 0.3                # 气泡间最小延迟(秒)
BUBBLE_DELAY_MAX = 4.0                # 气泡间最大延迟(秒)


# ═══════════════ 图片 ═══════════════
LOCAL_IMG_DIR = Path("local_images")
LOCAL_IMG_DIR.mkdir(exist_ok=True)
IMG_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'}
IMG_CMD_RE = re.compile(r'\[IMG[：:](.+?)\]', re.IGNORECASE)
IMG_CACHE_MAX_AGE = 30 * 60           # 图片缓存有效期(秒)


# ═══════════════ 语音 ═══════════════
VOICE_ENABLED = True                  # 是否启用语音转文本
VOICE_ASR_MODEL = "Qwen/Qwen3-VL-32B-Instruct"  # 暂用VL模型，后续可换whisper
VOICE_MAX_SIZE = 5 * 1024 * 1024      # 最大语音文件大小(5MB)

# ── TTS 文本转语音 ──
TTS_ENABLED = True                    # 是否启用 TTS
TTS_MODEL = "FunAudioLLM/CosyVoice2-0.5B"
TTS_VOICE = "speech:test-audio-1:qhhc3k2nuc:khntvbjxtxykvscpwsxf"  # 自定义音色
TTS_RESPONSE_FORMAT = "mp3"           # 输出格式: mp3/opus/wav/pcm
TTS_SAMPLE_RATE = 32000               # 采样率
TTS_SPEED = 1.0                       # 语速 0.25-4.0
TTS_GAIN = 0                          # 音量增益 -10 到 10
TTS_MAX_CHARS = 400                   # 单次 TTS 最大字符数（超出截断）
TTS_AUTO_ENABLED = True               # 默认开启语音回复，用 /语音 关闭


# ═══════════════ 群聊语义大脑 ═══════════════
GROUP_BRAIN_ENABLED = True             # 是否启用语义大脑（替代旧概率系统）
GROUP_BRAIN_MODEL = "deepseek-v4-flash"  # 裁判模型（DeepSeek 官方，快速便宜）
GROUP_BRAIN_MAX_CONTEXT = 12           # 裁判时最多传最近N条消息

# ── 主动参与控制 ──
PROACTIVE_COOLDOWN_SECS = 0            # 主动发言后至少等N秒才能再次主动发言
PROACTIVE_MIN_MSGS_SINCE_BOT = 4       # 或群内至少N条新消息后才能再次发言
PROACTIVE_TOPIC_INTEREST_THRESHOLD = 3 # 话题兴趣度阈值（normal模式）：>=此值主动参与
PROACTIVE_TOPIC_ACTIVE_THRESHOLD = 2   # 话题兴趣度阈值（active模式）
PROACTIVE_TOPIC_CHATTY_THRESHOLD = 1   # 话题兴趣度阈值（chatty模式）
PROACTIVE_QUEUE_JOIN_ENABLED = True    # 是否参与队形/刷屏（True=100%参与）


# ═══════════════ 以下为旧概率参数（已废弃，保留兼容） ═══════════════
TOPIC_SNIFF_ENABLED = True            # 已废弃：由 group_brain 替代
TOPIC_SNIFF_KEYWORDS = [
    # 技术/AI
    "ai", "人工智能", "chatgpt", "gpt", "deepseek", "模型", "大模型",
    "编程", "代码", "python", "插件", "bot", "机器人", "算法",
    # 游戏
    "游戏", "原神", "星铁", "崩坏", "方舟", "王者", "lol",
    "抽卡", "深渊", "副本", "boss", "通关", "配队",
    # 二次元/动漫
    "动漫", "番剧", "新番", "追番", "cos", "手办", "周边",
    # 日常吐槽/八卦
    "笑死", "绷不住", "离谱", "无语", "救命", "绝了", "震惊",
    # 吃喝玩乐
    "好吃", "奶茶", "火锅", "烧烤", "外卖", "探店", "打卡",
    # 生活话题
    "工作", "加班", "考试", "论文", "答辩", "面试", "offer",
    "工资", "租房", "搬家", "快递", "放假", "旅游",
    # 情感/社交
    "恋爱", "分手", "表白", "暗恋", "crush", "前任",
    # 热点/梗
    "热搜", "新闻", "出事了", "火", "爆", "塌房",
]
GROUP_COOLDOWN_BASE = 0               # 群聊基础冷却(秒)
GROUP_COOLDOWN_ACTIVE = 0             # 群活跃时冷却(秒)
GROUP_COOLDOWN_QUIET = 0              # 群冷清时冷却(秒)
GROUP_COOLDOWN_HOT = 0                # 多人讨论时冷却(秒)
GROUP_QUESTION_CHANCE = 0.95          # 检测到提问时的回复概率
GROUP_EMOTION_CHANCE = 0.90           # 检测到情绪时的回复概率
GROUP_SHARE_CHANCE = 0.70             # 检测到分享/吐槽时的回复概率
GROUP_TOPIC_CHANCE = 0.85             # 话题关联时的回复概率
GROUP_DISCUSSION_CHANCE = 0.75        # 多人讨论时的回复概率
GROUP_MASTER_BOOST = 0.50             # 主人消息基础概率（不强制，但倾向回）
GROUP_RANDOM_BASE = 0.06              # 随机兜底概率（低，主要靠信号触发）
GROUP_DISCUSSION_MIN_USERS = 3        # 视为"多人讨论"的最小不同发言人数


# ═══════════════ 每日播报 ═══════════════
DAILY_BRIEF_ENABLED = True            # 是否启用扩展每日播报
DAILY_BRIEF_HOUR = 8                  # 播报时间(时)
DAILY_BRIEF_MINUTE = 0                # 播报时间(分)
DAILY_BRIEF_INCLUDE_WEATHER = False   # 是否包含天气（需额外API）


# ═══════════════ AI 生图 ═══════════════
IMAGE_GEN_ENABLED = True              # 是否启用 AI 生图
IMAGE_GEN_DEFAULT_MODEL = "gpt-image-2-4k"
IMAGE_GEN_DEFAULT_SIZE = "1024x1024"    # 默认尺寸
IMAGE_GEN_API_KEY = os.getenv("IMAGE_GEN_API_KEY", "").strip() or SF_API_KEY
IMAGE_GEN_BASE_URL = os.getenv("IMAGE_GEN_BASE_URL", "").strip() or "https://newapi-shanghai.qianye.host"
IMAGE_GEN_DAILY_LIMIT = 5             # master 每日限额
IMAGE_GEN_DAILY_LIMIT_CLOSE = 2       # 熟人每日限额
IMAGE_GEN_DAILY_LIMIT_OTHER = 1       # 其他人每日限额


# ═══════════════ 本地搜索 ═══════════════
SEARCH_KNOWLEDGE_ENABLED = True       # 是否启用知识库搜索
SEARCH_INCLUDE_MEMORIES = True        # 搜索是否包含事实记忆
SEARCH_INCLUDE_SUMMARIES = True       # 搜索是否包含聊天摘要
SEARCH_MAX_RESULTS = 10               # 搜索最大返回条数


# ═══════════════ 联网搜索 ═══════════════
WEB_SEARCH_ENABLED = True             # 是否启用联网搜索
WEB_SEARCH_MAX_RESULTS = 5            # 搜索最大返回条数
WEB_SEARCH_REGION = "cn-zh"           # DuckDuckGo 搜索区域

# ═══════════════ 音乐 ═══════════════
MUSIC_ENABLED = True                  # 是否启用音乐发送

# ═══════════════ 网页解析 ═══════════════
WEB_PAGE_ENABLED = True               # 是否启用网页截屏解析
WEB_PAGE_SCREENSHOT_TIMEOUT = 30000   # 截屏超时(ms)
WEB_PAGE_MAX_TEXT = 2000              # 提取文本最大字符数

# ═══════════════ 文档生成 ═══════════════
DOC_GEN_ENABLED = True                # 是否启用文档生成
DOC_GEN_MAX_LENGTH = 5000             # 文档最大字符数
DOC_GEN_THRESHOLD = 800               # 回复超过此长度自动转文件


# ═══════════════ 群管理 ═══════════════
GROUP_MANAGER_ENABLED = True          # 是否启用群管理
POLL_DEFAULT_DURATION = 30            # 投票默认时长(分钟)
WELCOME_DEFAULT_MSG = "欢迎 {name} 进群！"