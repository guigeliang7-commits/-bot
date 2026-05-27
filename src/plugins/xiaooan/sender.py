"""小安拟人发送引擎"""

import re
import random
import asyncio
from datetime import datetime

from nonebot.adapters.onebot.v11 import Bot, MessageSegment

from .config import IMG_CMD_RE
from .logger import log


def _human_delay(user_len, reply_len, emotion, is_complex):
    read_t = max(0.2, min(2.0, user_len / random.uniform(6, 10)))
    if is_complex:
        think_t = random.uniform(1.5, 3.5)
    elif emotion in ("seeking_help",):
        think_t = random.uniform(1.0, 2.5)
    elif emotion in ("angry", "sad", "anxious"):
        think_t = random.uniform(1.0, 3.0)
    elif emotion in ("happy", "flirty"):
        think_t = random.uniform(0.3, 1.0)
    else:
        think_t = random.uniform(0.5, 2.0)
    type_t = max(0.2, min(3.0, reply_len / random.uniform(4, 8)))
    total = read_t + think_t + type_t
    hour = datetime.now().hour
    if 0 <= hour < 7:
        total *= random.uniform(1.1, 1.5)
    roll = random.random()
    if roll < 0.08:
        total = random.uniform(0.2, 0.6)
    elif roll < 0.15:
        total = random.uniform(0.5, 1.2)
    elif roll > 0.95:
        total += random.uniform(2.0, 4.0)
    return max(0.2, min(6.0, total))


def _bubble_delay(prev_len, next_len, idx, emotion):
    base = random.uniform(0.6, 1.8)
    if next_len < 8:
        base = random.uniform(0.3, 0.8)
    if idx >= 2:
        base += random.uniform(0.2, 0.6)
    if emotion == "happy":
        base *= 0.7
    type_t = max(0.1, next_len / random.uniform(5, 9))
    total = base + type_t * 0.5
    return max(0.3, min(4.0, total))


def _should_split(text):
    """将文本按自然边界拆成候选气泡。"""
    # 1. 优先按空行分段（模型指定的分段）
    parts = [b.strip() for b in re.split(r'\n\s*\n', text) if b.strip()]
    if len(parts) >= 2:
        return parts

    # 2. 没有空行 → 尝试按单换行 + 短行条件
    if '\n' in text:
        lines = [l.strip() for l in text.split('\n') if l.strip()]
        if 2 <= len(lines) <= 3 and all(len(l) < 35 for l in lines):
            if not lines[0].endswith(('，', '、', '：', ':')):
                return lines
        return [text]

    # 3. 没有换行但文本较长 → 按句末标点自然断句
    if len(text) > 60:
        chunks = _split_on_sentence_boundaries(text)
        if len(chunks) >= 2:
            return chunks

    return [text]


def _split_on_sentence_boundaries(text: str) -> list:
    """按 。！？!? 等句末标点拆分，保留标点在句尾。"""
    # 在句末标点后拆分，保留标点
    parts = re.split(r'(?<=[。！？!?])\s*', text)
    chunks = [p.strip() for p in parts if p.strip()]
    if len(chunks) < 2:
        return [text]
    # 合并太短的 chunks（< 8 字合并到前一个）
    merged = []
    for c in chunks:
        if merged and len(c) < 8:
            merged[-1] = merged[-1] + c
        else:
            merged.append(c)
    return merged if len(merged) >= 2 else [text]


def _dedupe_bubbles(bubbles: list) -> list:
    """相邻去重：删除空 bubble，相邻相同/高度相似只保留一条。"""
    if not bubbles:
        return []
    result = []
    for b in bubbles:
        b = b.strip()
        if not b:
            continue
        if result and _bubbles_equal(result[-1], b):
            continue
        result.append(b)
    return result


def _bubbles_equal(a: str, b: str) -> bool:
    """两个 bubble 是否视为相同。"""
    return a.strip() == b.strip()


def _decide_bubble_budget(reply_mode: str, text: str, is_group: bool) -> dict:
    """根据回复模式决定气泡数量范围。"""
    budgets = {
        "silent":        {"target": 0, "max": 0},
        "tiny":          {"target": 1, "max": 1},
        "short":         {"target": 1, "max": 2},
        "normal":        {"target": 2, "max": 3},
        "playful":       {"target": 2, "max": 3},
        "comfort":       {"target": 2, "max": 4},
        "rich":          {"target": 3, "max": 5},
        "deep_companion": {"target": 3, "max": 5},
        "step_by_step":  {"target": 4, "max": 6},
    }

    b = dict(budgets.get(reply_mode, {"target": 2, "max": 3}))

    # 群聊收紧
    if is_group:
        b["max"] = min(b["max"], 3)
        b["target"] = min(b["target"], 2)

    # target 仅为倾向，不做强制合并；max 是硬上限
    return b


def _fit_bubbles_to_budget(bubbles: list, target: int, max_n: int) -> list:
    """将气泡列表适配到预算范围。
    target 仅作为参考倾向，不强制合并。
    max_n 是硬上限。
    """
    if not bubbles:
        return []
    if max_n <= 0:
        return []
    # 超过 max 时才合并最小的相邻气泡，避免刷屏
    if len(bubbles) > max_n:
        bubbles = _merge_to_target(bubbles, max_n)
    return bubbles


def _merge_to_target(bubbles: list, target: int) -> list:
    """将气泡列表合并到接近 target 数量（只在超过 max 时调用）。"""
    if target <= 0:
        return []
    while len(bubbles) > target and len(bubbles) >= 2:
        best_i = 0
        best_len = len(bubbles[0]) + len(bubbles[1])
        for i in range(len(bubbles) - 1):
            combined = len(bubbles[i]) + len(bubbles[i + 1])
            if combined < best_len:
                best_len = combined
                best_i = i
        bubbles[best_i] = bubbles[best_i] + "\n" + bubbles[best_i + 1]
        bubbles.pop(best_i + 1)
    return bubbles


async def send_bubbles(bot, text, is_group, gid, mid, uid,
                       rel_level="stranger", emotion="neutral",
                       user_text_len=0, is_complex=False,
                       cancel_check=None, reply_mode="normal",
                       use_reply=False):
    from .state import msg_q


    text = text.strip()
    if not text:
        log.info(f"[send_bubbles] 空文本，跳过发送")
        return

    bubbles = _should_split(text)
    if not bubbles:
        log.info(f"[send_bubbles] _should_split 返回空，跳过发送")
        return

    # 相邻去重
    bubbles = _dedupe_bubbles(bubbles)
    if not bubbles:
        log.info(f"[send_bubbles] 去重后为空，跳过发送")
        return

    # 气泡预算（target 倾向 + max 硬上限）
    budget = _decide_bubble_budget(reply_mode, text, is_group)
    log.info(f"[send_bubbles] reply_mode={reply_mode} budget={budget} bubbles_before={len(bubbles[:])}")
    bubbles = _fit_bubbles_to_budget(bubbles, budget["target"], budget["max"])
    if not bubbles:
        log.info(f"[send_bubbles] _fit_bubbles_to_budget 返回空 (budget max={budget['max']})，跳过发送")
        return

    first_delay = _human_delay(user_text_len,
                               len(bubbles[0]) if bubbles else 10,
                               emotion, is_complex)
    await asyncio.sleep(first_delay)

    if cancel_check and cancel_check():
        log.info("[打断] 发送前检测到新消息")
        return

    log.info(f"[send_bubbles] 准备发送 {len(bubbles)} 个气泡, use_reply={use_reply}, is_group={is_group}, gid={gid}")

    first_text_sent = False

    for i, bubble in enumerate(bubbles):
        if not bubble:
            continue

        if cancel_check and cancel_check():
            log.info(f"[打断] 发送中被打断，剩余{len(bubbles)-i}条")
            break

        if i > 0 and msg_q.get(uid):
            log.info(f"[中断] 用户有新消息，停止剩余{len(bubbles)-i}条")
            break

        img_m = IMG_CMD_RE.search(bubble)
        if img_m:
            # 不再发送表情包/贴纸图片，只保留文字部分
            text_part = IMG_CMD_RE.sub('', bubble).strip()
            if not text_part:
                continue
            msg = MessageSegment.text(text_part)
            if use_reply and not first_text_sent:
                msg = MessageSegment.reply(mid) + msg
                first_text_sent = True
            try:
                if is_group:
                    await bot.send_group_msg(group_id=gid, message=msg)
                else:
                    await bot.send_private_msg(user_id=uid, message=msg)
            except Exception as e:
                log.warning(f"[发送失败] {e}")
            continue

        msg = MessageSegment.text(bubble)
        if use_reply and not first_text_sent:
            msg = MessageSegment.reply(mid) + msg
            first_text_sent = True

        try:
            if is_group:
                await bot.send_group_msg(group_id=gid, message=msg)
            else:
                await bot.send_private_msg(user_id=uid, message=msg)
        except Exception as e:
            log.warning(f"[发送失败] {e}")

        if i < len(bubbles) - 1:
            next_len = len(bubbles[i + 1]) if i + 1 < len(bubbles) else 10
            delay = _bubble_delay(len(bubble), next_len, i, emotion)
            await asyncio.sleep(delay)
async def send_proactive_bubbles(bot, uid, gid, text):
    bubbles = _should_split(text)
    bubbles = bubbles[:3]
    for i, bubble in enumerate(bubbles):
        try:
            if gid:
                msg = (MessageSegment.at(uid) + " " + bubble) if i == 0 else bubble
                await bot.send_group_msg(group_id=gid, message=msg)
            else:
                await bot.send_private_msg(user_id=uid, message=bubble)
        except Exception as e:
            log.warning(f"[主动发送失败] {e}")
        if i < len(bubbles) - 1:
            next_len = len(bubbles[i + 1]) if i + 1 < len(bubbles) else 10
            await asyncio.sleep(_bubble_delay(len(bubble), next_len, i, "neutral"))