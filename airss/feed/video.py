"""把「需要跑 JS 才能播」的播放器嵌入解析成浏览器能直接播的流。

背景：不少站点（BBC 是最典型的一个）正文里的视频是一个空壳 `<div>`，
真正的播放器由页面脚本挂载；我们抽出来的 iframe 指向它们的嵌入页，那个
页面在**第三方站点里**根本不会初始化播放器——`embeddedMedia.playerInstances`
恒为 0，一条媒体请求都不发，界面上只剩一张封面图和标题。玩家点了播放，
什么也不会发生。

能绕开的只有直链：嵌入页的数据里带着内部 versionId，把它交给
mediaselector 就能换到 HLS 清单，而清单与分片的 CORS 是 `*`，
前端用 hls.js 直接播即可。这里负责“换”的那一步。

地址带签名（`__gda__=...`，有效期约 24 小时），所以**不能入库**，
必须每次现取；进程内缓存半小时足够，过期重取一次就好。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass

import httpx

from airss.feed.fetch import fetch

log = logging.getLogger(__name__)

# BBC 的嵌入页。bbc.com 与 bbc.co.uk 是两个独立入口，正文里两种都会出现。
_BBC_EMBED_RE = re.compile(
    r"^https?://(?:www\.)?bbc\.(?:com|co\.uk)/ws/av-embeds/", re.IGNORECASE
)
# 嵌入页的 __NEXT_DATA__ 里，主媒体块的 model 带 versions[].versionId。
# 用正则而不是解析整块 JSON：这份数据有 38KB 且结构随改版变动，
# 只锚定一个字段比绑定整条路径更耐用。
_BBC_VERSION_RE = re.compile(r'"versions"\s*:\s*\[\s*\{\s*"versionId"\s*:\s*"([\w-]+)"')
_BBC_IMAGE_RE = re.compile(r'"imageUrl"\s*:\s*"((?:[^"\\]|\\.)*)"')

_BBC_MEDIASELECTOR = (
    "https://open.live.bbc.co.uk/mediaselector/6/select/version/3.0/"
    "mediaset/pc/cvid/urn:bbc:pips:pid:{pid}/format/json/cors/1"
)
# 封面图地址里的 $recipe 是源站自己的尺寸占位符，换成具体尺寸才拿得到图
_BBC_POSTER_WIDTH = "1024x576"

EMBED_MAX_BYTES = 2 * 1024 * 1024
CACHE_TTL_SECONDS = 1800.0
CACHE_MAX_ENTRIES = 128


@dataclass(frozen=True)
class VideoStream:
    """浏览器能直接播的一条流。`kind` 目前只有 `hls`。"""

    kind: str
    src: str
    poster: str | None = None


# 进程内缓存。键是嵌入页地址，值是 (写入时刻, 结果)。
# 用单调时钟：系统时间被改（时区、NTP 纠偏）不会让缓存永久失效。
_cache: dict[str, tuple[float, VideoStream | None]] = {}


async def resolve(src: str, *, client: httpx.AsyncClient | None = None) -> VideoStream | None:
    """把嵌入页地址解析成可播流。不认识或解析不出来返回 None。

    调用方据此决定“用播放器替代 iframe”还是“保留 iframe 让用户点进原站”。
    """
    if not src:
        return None
    now = time.monotonic()
    hit = _cache.get(src)
    if hit is not None and now - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]

    stream: VideoStream | None = None
    if _BBC_EMBED_RE.match(src):
        stream = await _resolve_bbc(src, client=client)

    _remember(src, stream, now)
    return stream


def _remember(src: str, stream: VideoStream | None, now: float) -> None:
    if len(_cache) >= CACHE_MAX_ENTRIES:
        # 只清过期项；整体清空会让热门文章每轮都重解析一次。
        for key, (stamp, _) in list(_cache.items()):
            if now - stamp >= CACHE_TTL_SECONDS:
                del _cache[key]
        if len(_cache) >= CACHE_MAX_ENTRIES:
            _cache.clear()
    _cache[src] = (now, stream)


def clear_cache() -> None:
    """测试用：清掉进程内缓存。"""
    _cache.clear()


async def _resolve_bbc(src: str, *, client: httpx.AsyncClient | None) -> VideoStream | None:
    page = await _fetch_text(src, client=client)
    if not page:
        return None

    version = _BBC_VERSION_RE.search(page)
    if version is None:
        log.info("BBC 嵌入页里没找到 versionId：%s", src)
        return None

    poster = _bbc_poster(page)
    listing = await _fetch_text(
        _BBC_MEDIASELECTOR.format(pid=version.group(1)), client=client
    )
    if not listing:
        return None
    try:
        payload = json.loads(listing)
    except ValueError:
        log.info("mediaselector 返回的不是 JSON：%s", src)
        return None

    href = _pick_hls(payload)
    if href is None:
        log.info("mediaselector 没有给出 HLS 连接：%s", src)
        return None
    return VideoStream(kind="hls", src=href, poster=poster)


def _pick_hls(payload: object) -> str | None:
    """从 mediaselector 的 `media[]` 里取一条 https 的 HLS 清单。

    同时给了 hls / dash / 缩略图三组连接，只认 HLS：Chrome 与 Safari
    都能靠 hls.js 或原生解码播，DASH 得再引一个库。
    """
    if not isinstance(payload, dict):
        return None
    media = payload.get("media")
    if not isinstance(media, list):
        return None
    for item in media:
        if not isinstance(item, dict) or item.get("kind") != "video":
            continue
        connections = item.get("connection")
        if not isinstance(connections, list):
            continue
        for connection in connections:
            if not isinstance(connection, dict):
                continue
            if connection.get("transferFormat") != "hls":
                continue
            href = connection.get("href")
            if isinstance(href, str) and href.startswith("https://"):
                return href
    return None


def _bbc_poster(page: str) -> str | None:
    match = _BBC_IMAGE_RE.search(page)
    if match is None:
        return None
    value = match.group(1).replace("\\/", "/").strip()
    if not value:
        return None
    if value.startswith("//"):
        value = "https:" + value
    elif not value.startswith(("http://", "https://")):
        value = "https://" + value
    return value.replace("$recipe", _BBC_POSTER_WIDTH)


async def _fetch_text(url: str, *, client: httpx.AsyncClient | None) -> str | None:
    try:
        result = await fetch(url, client=client, max_bytes=EMBED_MAX_BYTES)
    except Exception as exc:  # noqa: BLE001 - 解析失败等同于“没有可播流”
        log.info("解析播放器失败 %s: %s", url, exc)
        return None
    if not result.body:
        return None
    return result.body.decode("utf-8", errors="replace")


__all__ = ["CACHE_TTL_SECONDS", "VideoStream", "clear_cache", "resolve"]
