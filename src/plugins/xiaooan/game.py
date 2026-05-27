"""小安小游戏 — 运势/人品/骰子/成语接龙/真心话大冒险/猜数字"""

import re
import random
import time
from datetime import datetime
from typing import Optional


GAME_PATTERNS = {
    "fortune":     re.compile(r'(今日运势|运势|今天运气|抽个签|抽签)', re.IGNORECASE),
    "luck":        re.compile(r'(今日人品|人品值|测人品|查人品)', re.IGNORECASE),
    "dice":        re.compile(r'(掷骰子|投骰子|roll|摇骰子)', re.IGNORECASE),
    "chengyu":     re.compile(r'(成语接龙|开始成语接龙|玩成语)', re.IGNORECASE),
    "truth_dare":  re.compile(r'(真心话大冒险|真心话|大冒险)', re.IGNORECASE),
    "guess_num":   re.compile(r'(猜数字|猜数|猜数字游戏)', re.IGNORECASE),
}

# ── 成语接龙状态 ──
_chengyu_state: dict = {}   # {uid: {"last_word": "尾字", "used": set()}}

# 成语库（常见成语，按尾字索引）
_CHENGYU_LIST = [
    "一心一意", "意气风发", "发奋图强", "强人所难", "难能可贵",
    "贵人多忘", "忘恩负义", "义不容辞", "辞旧迎新", "新陈代谢",
    "谢天谢地", "地大物博", "博古通今", "今非昔比", "比比皆是",
    "是非曲直", "直言不讳", "讳莫如深", "深入浅出", "出生入死",
    "死去活来", "来龙去脉", "脉脉含情", "情投意合", "合情合理",
    "理直气壮", "壮志凌云", "云开雾散", "散兵游勇", "勇往直前",
    "前仆后继", "继往开来", "来日方长", "长驱直入", "入木三分",
    "分秒必争", "争先恐后", "后来居上", "上行下效", "效犬马力",
    "力不从心", "心花怒放", "放虎归山", "山穷水尽", "尽心尽力",
    "力挽狂澜", "滥竽充数", "数一数二", "二话不说", "说三道四",
    "四面楚歌", "歌舞升平", "平易近人", "人山人海", "海阔天空",
    "空前绝后", "后来居上", "上善若水", "水落石出", "出类拔萃",
    "画龙点睛", "睛目不凡", "繁花似锦", "锦上添花", "花好月圆",
    "圆满成功", "功成名就", "就地取材", "材大难用", "用心良苦",
    "苦尽甘来", "来者不拒", "拒人千里", "里应外合", "合二为一",
    "一马当先", "先发制人", "人定胜天", "天长地久", "久负盛名",
    "名正言顺", "顺其自然", "然然自得", "得意洋洋", "洋洋大观",
    "观者如云", "云淡风轻", "轻而易举", "举一反三", "三心二意",
    "意气用事", "事在人为", "为所欲为", "为非作歹", "待人接物",
    "物以类聚", "聚精会神", "神采飞扬", "扬眉吐气", "气吞山河",
]

# 预建索引：首字 → 成语列表
_CHENGYU_BY_FIRST: dict = {}
for cy in _CHENGYU_LIST:
    first = cy[0]
    _CHENGYU_BY_FIRST.setdefault(first, []).append(cy)

# 真心话题库
_TRUTH_QUESTIONS = [
    "最近一次撒谎是什么时候？",
    "你最喜欢的人是谁？",
    "最尴尬的一件事是什么？",
    "做过最疯狂的事是什么？",
    "最害怕失去什么？",
    "暗恋过谁？",
    "上一次哭是因为什么？",
    "最不愿意面对的回忆是什么？",
    "说过最大的谎是什么？",
    "有什么奇怪的癖好？",
    "最想对谁说对不起？",
    "如果明天是世界末日，今天会做什么？",
]

# 大冒险任务
_DARE_TASKS = [
    "换一个搞笑的QQ头像，保持10分钟",
    "在群里发一句\"我是一只快乐的胖虎\"",
    "把QQ签名改成\"今天也是元气满满的一天\"",
    "给你最近聊天的人发表情包轰炸",
    "拍一张窗外的照片发过来",
    "接下来3句话模仿机器人说话",
    "用emoji描述你现在的状态",
    "给你通讯录第一个人发\"在吗\"然后撤回",
    "大喊一声（打字）：我是最棒的！",
]


def _chengyu_match(text: str, uid: int, uname: str) -> Optional[str]:
    """成语接龙逻辑。"""
    # 开始新游戏
    if re.search(r'(成语接龙|开始成语接龙|玩成语)', text):
        starter = random.choice(_CHENGYU_LIST)
        _chengyu_state[uid] = {"last_word": starter[-1], "used": {starter}}
        return (
            f"成语接龙开始！我先来：{starter}\n"
            f"下一个请接「{starter[-1]}」开头的成语\n"
            f"（说\"不玩了\"结束游戏）"
        )

    # 结束
    if "不玩了" in text or "结束" in text:
        if uid in _chengyu_state:
            used_count = len(_chengyu_state[uid].get("used", set()))
            del _chengyu_state[uid]
            return f"游戏结束！本轮玩了{used_count}个成语~"
        return None

    # 不在游戏中
    if uid not in _chengyu_state:
        return None

    # 检查接龙
    state = _chengyu_state[uid]
    last_word = state["last_word"]
    used = state["used"]

    # 提取可能的成语（4字中文）
    match = re.search(r'[一-鿿]{4}', text)
    if not match:
        return None
    candidate = match.group()

    # 首字匹配
    if candidate[0] != last_word:
        return f"不对哦，要用「{last_word}」开头！"

    # 是否用过
    if candidate in used:
        return f"「{candidate}」已经用过了！换一个「{last_word}」开头的成语"

    # 是否在词库中
    if candidate not in _CHENGYU_LIST:
        # 不在词库也给过（宽容）
        pass

    # 接受
    used.add(candidate)
    new_last = candidate[-1]
    state["last_word"] = new_last

    # bot 接一个
    bot_candidates = _CHENGYU_BY_FIRST.get(new_last, [])
    bot_candidates = [c for c in bot_candidates if c not in used]
    if bot_candidates:
        bot_pick = random.choice(bot_candidates)
        used.add(bot_pick)
        state["last_word"] = bot_pick[-1]
        return f"「{candidate}」接得好！我接「{bot_pick}」\n下一个请接「{bot_pick[-1]}」开头"
    else:
        del _chengyu_state[uid]
        return f"「{candidate}」……「{new_last}」字开头的成语我想不到了，你赢了！"


def _truth_dare(text: str, uname: str) -> Optional[str]:
    """真心话大冒险。"""
    if "真心话" in text and "大冒险" not in text:
        q = random.choice(_TRUTH_QUESTIONS)
        return f"真心话：{q}"
    if "大冒险" in text and "真心话" not in text:
        d = random.choice(_DARE_TASKS)
        return f"大冒险：{d}"
    if "真心话大冒险" in text:
        if random.random() < 0.5:
            q = random.choice(_TRUTH_QUESTIONS)
            return f"真心话：{q}"
        else:
            d = random.choice(_DARE_TASKS)
            return f"大冒险：{d}"
    return None


# ── 猜数字状态 ──
_guess_state: dict = {}   # {uid: {"target": int, "min": int, "max": int, "tries": int}}

# ── 群聊游戏冷却 ──
_group_game_cooldown: dict = {}  # {gid: {"luck": timestamp, "fortune": timestamp, ...}}
_GAME_COOLDOWN_SECS = {
    "luck": 300,      # 人品 5分钟内不重复
    "fortune": 300,   # 运势 5分钟内不重复
    "dice": 60,       # 骰子 1分钟
}


def _check_game_cooldown(gid: int, game_key: str) -> bool:
    """检查群聊中指定游戏是否在冷却中。返回 True 表示可以玩。"""
    if gid not in _group_game_cooldown:
        return True
    cooldown_secs = _GAME_COOLDOWN_SECS.get(game_key, 60)
    last_ts = _group_game_cooldown[gid].get(game_key, 0)
    return (time.time() - last_ts) >= cooldown_secs


def _set_game_cooldown(gid: int, game_key: str):
    """设置群聊游戏冷却时间。"""
    if gid not in _group_game_cooldown:
        _group_game_cooldown[gid] = {}
    _group_game_cooldown[gid][game_key] = time.time()


def _guess_number(text: str, uid: int, uname: str) -> Optional[str]:
    """猜数字游戏。"""
    # 开始
    if re.search(r'(猜数字|猜数|猜数字游戏)', text):
        target = random.randint(1, 100)
        _guess_state[uid] = {"target": target, "min": 1, "max": 100, "tries": 0}
        return f"猜数字游戏开始！我已经想好了一个1-100的数字，来猜吧~"

    # 不在游戏中 → 检查是否是续猜
    if uid not in _guess_state:
        return None

    # 解析数字
    num_match = re.search(r'\b(\d+)\b', text)
    if not num_match:
        return None
    guess = int(num_match.group(1))

    state = _guess_state[uid]
    state["tries"] += 1

    if guess < state["target"]:
        state["min"] = max(state["min"], guess + 1)
        return f"太小了！范围：{state['min']}-{state['max']}"
    elif guess > state["target"]:
        state["max"] = min(state["max"], guess - 1)
        return f"太大了！范围：{state['min']}-{state['max']}"
    else:
        tries = state["tries"]
        del _guess_state[uid]
        if tries <= 3:
            comment = "你是神仙吧！"
        elif tries <= 6:
            comment = "很厉害了！"
        elif tries <= 10:
            comment = "不错不错~"
        else:
            comment = "终于猜到了！"
        return f"猜对了！答案就是{state['target']}，你用了{tries}次。{comment}"


def check_game(text: str, uid: int, uname: str, is_group: bool = False, gid: int = 0) -> Optional[str]:
    """所有小游戏的统一入口。"""
    # ── 成语接龙 ──
    result = _chengyu_match(text, uid, uname)
    if result:
        return result

    # ── 猜数字 ──
    result = _guess_number(text, uid, uname)
    if result:
        return result

    # ── 真心话大冒险 ──
    if GAME_PATTERNS["truth_dare"].search(text):
        return _truth_dare(text, uname)

    # ── 运势（群聊加冷却）──
    if GAME_PATTERNS["fortune"].search(text):
        if is_group and gid:
            if not _check_game_cooldown(gid, "fortune"):
                return None  # 冷却中，不回复
            _set_game_cooldown(gid, "fortune")
        fortunes = ["大吉", "中吉", "小吉", "吉", "末吉", "中平", "小凶", "末凶", "凶"]
        weights = [10, 15, 20, 20, 15, 10, 5, 3, 2]
        tips = ["适合摸鱼", "适合学习", "适合打游戏", "适合早睡",
                "适合吃好的", "适合躺平", "适合出门走走", "适合听歌",
                "适合和朋友聊天", "适合看番"]
        rnd = random.Random(int(datetime.now().strftime("%Y%m%d")) + uid)
        fortune = rnd.choices(fortunes, weights=weights, k=1)[0]
        tip = rnd.choice(tips)
        lucky_num = rnd.randint(1, 99)
        comment = ""
        if "大吉" in fortune:
            comment = "今天是你的幸运日！"
        elif "凶" in fortune:
            comment = "今天低调一点就好~"
        result = (
            f"🔮 {uname}的今日运势\n\n"
            f"{fortune}\n幸运数字：{lucky_num}\n今日提示：{tip}"
        )
        if comment:
            result += f"\n{comment}"
        return result

    # ── 人品（群聊加冷却）──
    if GAME_PATTERNS["luck"].search(text):
        if is_group and gid:
            if not _check_game_cooldown(gid, "luck"):
                return None  # 冷却中，不回复
            _set_game_cooldown(gid, "luck")
        rnd = random.Random(int(datetime.now().strftime("%Y%m%d")) + uid)
        rp = rnd.randint(1, 100)
        if rp >= 90:
            c = "人品爆棚"
        elif rp >= 70:
            c = "不错不错"
        elif rp >= 50:
            c = "还行 正常"
        elif rp >= 30:
            c = "一般般"
        else:
            c = "今天小心点吧"
        bar_len = rp // 5
        bar = "█" * bar_len + "░" * (20 - bar_len)
        return f"🎲 {uname}的今日人品：{rp}/100\n{bar}\n{c}"

    # ── 骰子（群聊加冷却）──
    if GAME_PATTERNS["dice"].search(text):
        if is_group and gid:
            if not _check_game_cooldown(gid, "dice"):
                return None
            _set_game_cooldown(gid, "dice")
        dice_match = re.search(r'[dD]?(\d+)', text)
        faces = 6
        if dice_match:
            val = int(dice_match.group(1))
            if 2 <= val <= 100:
                faces = val
        result = random.randint(1, faces)
        return f"🎲 {uname}掷出了 {result}（d{faces}）"

    return None