"""小安音乐发送模块"""

import re
import os
import asyncio
import tempfile
from typing import Optional, Dict

try:
    import httpx
except ImportError:
    httpx = None

try:
    from .logger import log
except (ImportError, SystemError):
    import logging
    log = logging.getLogger("music")


# ═══════════════ 配置 ═══════════════

MUSIC_ENABLED = True


# ═══════════════ 触发检测 ═══════════════

_MUSIC_TRIGGER = re.compile(
    r'(?:放首歌|来首歌|来首音乐|放个音乐|推荐一首歌|推荐首歌|'
    r'来点音乐|想听歌|想听音乐|放一首|来一首|播放|'
    r'唱首歌|唱一首|有没有.*歌|点首歌|点一首|'
    r'我想听|想听.{2,}|来一首.+|放一首.+|来首.+|放首.+)',
    re.IGNORECASE,
)

_MUSIC_QUERY_EXTRACT = re.compile(
    r'(?:放首|来首|推荐一首|来一首|播放|想听|点首|点一首|唱首)\s*(.+?)(?:的歌|的音乐|吧|呗|给我|$)',
    re.IGNORECASE,
)

_MUSIC_RANDOM_TRIGGER = re.compile(
    r'^(?:放首歌|来首歌|来首音乐|放个音乐|来点音乐|想听歌|想听音乐)'
    r'(?:吧|呗|啊|呀|嘛|噻)?$',
    re.IGNORECASE,
)


def detect_music_request(text: str) -> Optional[str]:
    """
    检测音乐请求。
    返回 None = 不是音乐请求
    返回搜索词字符串（可能为空表示随机推荐）
    """
    if not MUSIC_ENABLED:
        return None

    text = text.strip()
    if not text:
        return None

    if not _MUSIC_TRIGGER.search(text):
        return None

    if _MUSIC_RANDOM_TRIGGER.match(text):
        return "热门歌曲"

    m = _MUSIC_QUERY_EXTRACT.search(text)
    if m:
        query = m.group(1).strip()
        if len(query) >= 1:
            return query

    clean = re.sub(
        r'(?:放首|来首|推荐一首|来一首|播放|想听|点首|点一首|唱首|'
        r'的歌|的音乐|吧|呗|给我听|给我)',
        '', text
    ).strip()
    return clean if len(clean) >= 1 else "热门歌曲"


# ═══════════════ QQ 音乐搜索 ═══════════════

_QQ_MUSIC_SEARCH_URL = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"


async def search_qq_music(query: str) -> Optional[Dict]:
    """
    搜索 QQ 音乐，返回第一个结果。
    返回 {song_id, title, artist, album} 或 None
    """
    if not httpx:
        log.error("[音乐] httpx 未安装")
        return None

    params = {
        "w": query,
        "format": "json",
        "p": 1,
        "n": 3,
        "cr": 1,
    }
    headers = {
        "Referer": "https://y.qq.com",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(_QQ_MUSIC_SEARCH_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        song_list = data.get("data", {}).get("song", {}).get("list", [])
        if not song_list:
            return None

        song = song_list[0]
        song_id = song.get("songid") or song.get("id")
        song_mid = song.get("songmid", "")
        title = song.get("songname", "未知")
        singers = song.get("singer", [])
        artist = singers[0].get("name", "未知") if singers else "未知"
        album = song.get("albumname", "")
        album_mid = song.get("albummid", "")

        if not song_id:
            return None

        return {
            "song_id": int(song_id),
            "song_mid": song_mid,
            "title": title,
            "artist": artist,
            "album": album,
            "album_mid": album_mid,
        }

    except Exception as e:
        log.warning(f"[音乐] QQ音乐搜索失败: {type(e).__name__}: {e}")
        return None


# ═══════════════ 发送音乐 ═══════════════

MUSIC_DIR = os.path.join(tempfile.gettempdir(), "xiaooan_music")
os.makedirs(MUSIC_DIR, exist_ok=True)


async def _get_play_url(song_mid: str) -> Optional[str]:
    """获取 QQ 音乐播放链接。"""
    if not httpx or not song_mid:
        return None

    vkey_url = "https://u.y.qq.com/cgi-bin/musicu.fcg"
    payload = {
        "req_0": {
            "module": "vkey.GetVkeyServer",
            "method": "CgiGetVkey",
            "param": {
                "guid": "1234567890",
                "songmid": [song_mid],
                "songtype": [0],
                "uin": "0",
                "loginflag": 1,
                "platform": "20",
            }
        }
    }

    try:
        import json
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                vkey_url,
                params={"data": json.dumps(payload)},
                headers={"Referer": "https://y.qq.com"},
            )
            data = resp.json()
            midurlinfo = data.get("req_0", {}).get("data", {}).get("midurlinfo", [])
            if midurlinfo and midurlinfo[0].get("purl"):
                sip = data["req_0"]["data"].get("sip", ["http://ws.stream.qqmusic.qq.com/"])[0]
                return sip + midurlinfo[0]["purl"]
    except Exception as e:
        log.warning(f"[音乐] 获取播放URL失败: {e}")
    return None


async def _download_music(url: str, filename: str) -> Optional[str]:
    """下载音乐文件到临时目录。"""
    if not httpx:
        return None

    filepath = os.path.join(MUSIC_DIR, filename)
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"Referer": "https://y.qq.com"})
            if resp.status_code == 200 and len(resp.content) > 1000:
                with open(filepath, "wb") as f:
                    f.write(resp.content)
                return filepath
    except Exception as e:
        log.warning(f"[音乐] 下载失败: {e}")
    return None


async def send_music_card(bot, song_info: Dict, is_group: bool, gid: int, uid: int, mid: int) -> bool:
    """
    发送音乐：优先下载并以语音发送，失败则尝试卡片。
    返回是否成功。
    """
    song_mid = song_info.get("song_mid", "")
    song_id = song_info["song_id"]
    title = song_info["title"]
    artist = song_info["artist"]

    # 尝试获取播放链接并以语音发送
    if song_mid:
        play_url = await _get_play_url(song_mid)
        if play_url:
            filename = f"{song_mid}.m4a"
            filepath = await _download_music(play_url, filename)
            if filepath:
                try:
                    from nonebot.adapters.onebot.v11 import MessageSegment as MS
                    msg = MS.record(file=f"file://{filepath}")
                    if is_group and gid:
                        await bot.send_group_msg(group_id=gid, message=msg)
                    else:
                        await bot.send_private_msg(user_id=uid, message=msg)
                    log.info(f"[音乐] 语音发送成功: {title} - {artist}")
                    return True
                except Exception as e:
                    log.warning(f"[音乐] 语音发送失败: {e}, 尝试卡片方式")

    # fallback: 自定义音乐卡片
    jump_url = f"https://y.qq.com/n/ryqq/songDetail/{song_mid}" if song_mid else f"https://i.y.qq.com/v8/playsong.html?songid={song_id}"
    music_url = f"http://ws.stream.qqmusic.qq.com/{song_mid}.m4a" if song_mid else ""
    image_url = f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{song_info.get('album_mid', '')}.jpg"

    try:
        from nonebot.adapters.onebot.v11 import MessageSegment as MS

        msg = MS.music_custom(
            url=jump_url,
            audio=music_url,
            title=title,
            content=artist,
            img_url=image_url,
        )

        if is_group and gid:
            await bot.send_group_msg(group_id=gid, message=msg)
        else:
            await bot.send_private_msg(user_id=uid, message=msg)

        log.info(f"[音乐] 卡片发送成功: {title} - {artist}")
        return True

    except Exception as e:
        log.warning(f"[音乐] 卡片也失败: {e}")
        return False


# ═══════════════ 完整流程 ═══════════════

async def execute_music_flow(bot, text: str, is_group: bool, gid: int, uid: int, mid: int) -> Optional[str]:
    """
    完整音乐流程：检测 → 搜索 → 发送。
    返回回复文本（成功时），或 None（不是音乐请求或失败）。
    """
    query = detect_music_request(text)
    if query is None:
        return None

    log.info(f"[音乐] 搜索: {query}")
    song_info = await search_qq_music(query)

    if not song_info:
        return f"没找到「{query}」相关的歌，换个关键词试试？"

    sent = await send_music_card(bot, song_info, is_group, gid, uid, mid)
    if sent:
        return f"给你找了一首《{song_info['title']}》— {song_info['artist']}"
    else:
        return f"找到了《{song_info['title']}》但发送失败了，可能是网络问题。"
