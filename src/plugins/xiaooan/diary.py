"""
小安日记 v1.0
============
轻量日记功能：写日记 → 存日期索引 → 按日/月回顾。

触发：
  「写日记：今天学了React...」
  「今天日记：加班到很晚」
  「看日记」/「我的日记」
  「5月1日的日记」
  「本月总结」

存储：memory_data/diary/{uid}/{date}.json
"""

import os
import re
import json
import time
from datetime import datetime
from typing import Optional, List, Dict

try:
    from .logger import log
except Exception:
    import logging
    log = logging.getLogger("diary")

DIARY_DIR = os.path.join("memory_data", "diary")


def _ensure_dir(uid: str):
    path = os.path.join(DIARY_DIR, uid)
    os.makedirs(path, exist_ok=True)
    return path


def _diary_path(uid: str, date_str: str) -> str:
    return os.path.join(_ensure_dir(uid), f"{date_str}.json")


def _load_diary(uid: str, date_str: str) -> dict:
    path = _diary_path(uid, date_str)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"date": date_str, "entries": []}


def _save_diary(uid: str, date_str: str, data: dict):
    path = _diary_path(uid, date_str)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as e:
        log.warning(f"[日记] 写入失败 {uid}: {e}")


# ── 意图识别 ──

_WRITE_DIARY = re.compile(
    r'(?:写日记|记日记|今日日记|今天日记|今日总结|今天总结)'
    r'[：:，,\s]*(.+)',
    re.IGNORECASE,
)

_READ_DIARY_DATE = re.compile(
    r'(?:看日记|查看日记|读日记)\s*(\d{1,2})[月\-.](\d{1,2})',
    re.IGNORECASE,
)

_READ_DIARY_ALL = re.compile(
    r'(?:我的日记|所有日记|日记列表|看日记|查看日记|回顾日记)',
    re.IGNORECASE,
)

_MONTHLY_SUMMARY = re.compile(
    r'(?:本月总结|月度总结|月总结|这个月过得|这个月我|月回顾)',
    re.IGNORECASE,
)


def detect_diary_write(text: str) -> Optional[str]:
    """检测是否在写日记，返回日记内容。"""
    m = _WRITE_DIARY.search(text)
    if m:
        content = m.group(1).strip()
        if len(content) >= 2:
            return content
    return None


def detect_diary_read_date(text: str) -> Optional[str]:
    """检测是否在查看特定日期的日记，返回 'MM-DD'。"""
    m = _READ_DIARY_DATE.search(text)
    if m:
        return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return None


def is_diary_list(text: str) -> bool:
    """是否请求查看所有日记。"""
    return bool(_READ_DIARY_ALL.search(text))


def is_monthly_summary(text: str) -> bool:
    """是否请求月度总结。"""
    return bool(_MONTHLY_SUMMARY.search(text))


# ── 写日记 ──

def write_entry(uid: str, content: str):
    """写入一条日记。"""
    today = datetime.now().strftime("%Y-%m-%d")
    data = _load_diary(uid, today)
    entry = {
        "time": datetime.now().strftime("%H:%M"),
        "content": content,
    }
    data["entries"].append(entry)
    _save_diary(uid, today, data)
    log.info(f"[日记] {uid} 写入 {today}: {content[:40]}")


# ── 读日记 ──

def read_date(uid: str, date_str: str) -> Optional[str]:
    """读取特定日期的日记。date_str 格式: 'MM-DD'。"""
    now = datetime.now()
    # 补全年份
    full_date = f"{now.year}-{date_str}"
    data = _load_diary(uid, full_date)
    entries = data.get("entries", [])
    if not entries:
        return None

    lines = [f"📖 {date_str}的日记："]
    for e in entries:
        lines.append(f"  [{e.get('time', '?')}] {e['content']}")
    return "\n".join(lines)


def list_dates(uid: str) -> List[str]:
    """列出所有有日记的日期。"""
    dir_path = _ensure_dir(uid)
    dates = []
    for fname in os.listdir(dir_path):
        if fname.endswith(".json"):
            dates.append(fname.replace(".json", ""))
    dates.sort(reverse=True)
    return dates


def get_recent_entries(uid: str, days: int = 7) -> List[dict]:
    """获取最近 N 天的日记条目。"""
    dates = list_dates(uid)[:days]
    all_entries = []
    for d in dates:
        data = _load_diary(uid, d)
        for e in data.get("entries", []):
            e["_date"] = d
            all_entries.append(e)
    return all_entries


# ── 月度总结 ──

async def generate_monthly_summary(uid: str, uname: str) -> Optional[str]:
    """
    生成月度日记总结。
    用 LLM 聚合本月日记内容。
    """
    try:
        from .config import ds_client, DEEPSEEK_MODEL

        now = datetime.now()
        month_prefix = now.strftime("%Y-%m")
        dates = list_dates(uid)
        month_dates = [d for d in dates if d.startswith(month_prefix)]

        if not month_dates:
            return "这个月还没有写日记~"

        all_text = []
        for d in sorted(month_dates):
            data = _load_diary(uid, d)
            for e in data.get("entries", []):
                all_text.append(f"[{d}] {e.get('content', '')}")

        if not all_text:
            return "这个月的日记是空的~"

        combined = "\n".join(all_text[-30:])  # 取最近30条

        resp = await ds_client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[{
                "role": "user",
                "content": (
                    f"以下是{uname}这个月的日记摘录。请用2-4句话做一个温柔的个人月总结：\n"
                    f"- 情绪走向\n"
                    f"- 主要做了什么\n"
                    f"- 一句轻鼓励\n"
                    f"不要像机器分析，像朋友看完日记后的回应。\n\n"
                    f"{combined}"
                )
            }],
            max_tokens=250,
            temperature=0.7,
        )
        summary = resp.choices[0].message.content or ""
        header = f"📖 {uname}的{now.month}月总结\n{'─' * 20}\n"
        return header + summary.strip()

    except Exception as e:
        log.warning(f"[日记] 月总结生成失败: {e}")
        return None
