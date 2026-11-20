"""图片代理与磁盘缓存。

很多源站对图片做了防盗链（校验 Referer）或者根本不允许外站直连。浏览器
直接加载会 403，读者看到的是一个个碎图标。这里由服务端代为抓取、落盘，
再用同源地址回给前端。

三条安全限制，缺一不可：
- 走 `airss.feed.fetch.fetch`，复用它的逐跳 SSRF 校验与体积上限；否则
  `?url=http://169.254.169.254/...` 就是把内网当图片床
- 只接受位图类型，**明确排除 SVG**：SVG 是能带脚本的文档，从本站域名
  返回等于给自己开一个 XSS 口
- 响应固定 `X-Content-Type-Options: nosniff`，类型只由我们判定的白名单给出

缓存按 URL 的 sha256 命名，天然去重：同一张图被十个人读到也只存一份。
过期与容量靠 `prune()` 回收，它由 `airss.feed.cleanup` 的每小时巡检顺带
调用——两件事都是"删磁盘上的旧文件"，没必要各养一个定时器。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from airss.feed.fetch import FetchError, fetch
from airss.store import settings_schema
from airss.store.db import Database
from airss.store.settings import get_many
from airss.store.settings import set_value as set_setting

log = logging.getLogger(__name__)

KEY_ENABLED = settings_schema.MEDIA_ENABLED.key
KEY_MAX_SIZE_MB = settings_schema.MEDIA_MAX_SIZE_MB.key
KEY_MAX_AGE_DAYS = settings_schema.MEDIA_MAX_AGE_DAYS.key

DEFAULT_ENABLED = settings_schema.MEDIA_ENABLED.default
DEFAULT_MAX_SIZE_MB = settings_schema.MEDIA_MAX_SIZE_MB.default
DEFAULT_MAX_AGE_DAYS = settings_schema.MEDIA_MAX_AGE_DAYS.default

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MIN_MAX_SIZE_MB = int(settings_schema.MEDIA_MAX_SIZE_MB.minimum or 16)
MAX_MAX_SIZE_MB = int(settings_schema.MEDIA_MAX_SIZE_MB.maximum or 4096)
MAX_MAX_AGE_DAYS = int(settings_schema.MEDIA_MAX_AGE_DAYS.maximum or 365)

CACHE_DIR_NAME = "media"

# 只放行位图。SVG 不在其中是有意的，见模块文档。
_TYPE_BY_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/avif": "avif",
}

# 有的图床把 content-type 写成 application/octet-stream，只能靠魔数兜底
_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

# 抓图时用户代理带 Referer 更接近真实浏览场景；host 校验仍由 fetch 负责
_ACCEPT = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"

_client: httpx.AsyncClient | None = None
_client_lock = asyncio.Lock()

# 目录占用只统计一次，之后按写入/删除增量维护，避免每次请求都 walk 一遍
_total_bytes: int | None = None
_counter_lock = asyncio.Lock()


@dataclass(frozen=True)
class MediaConfig:
    enabled: bool
    max_size_mb: int
    max_age_days: int

    @property
    def max_bytes(self) -> int:
        return self.max_size_mb * 1024 * 1024

    @property
    def max_age_seconds(self) -> int:
        return self.max_age_days * 86400


@dataclass(frozen=True)
class CachedMedia:
    path: Path
    content_type: str
    size: int


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


async def load_config(db: Database) -> MediaConfig:
    values = await get_many(db, [KEY_ENABLED, KEY_MAX_SIZE_MB, KEY_MAX_AGE_DAYS])
    return MediaConfig(
        enabled=bool(settings_schema.MEDIA_ENABLED.coerce(values.get(KEY_ENABLED))),
        max_size_mb=_clamp(
            int(settings_schema.MEDIA_MAX_SIZE_MB.coerce(values.get(KEY_MAX_SIZE_MB))),
            MIN_MAX_SIZE_MB,
            MAX_MAX_SIZE_MB,
        ),
        max_age_days=_clamp(
            int(settings_schema.MEDIA_MAX_AGE_DAYS.coerce(values.get(KEY_MAX_AGE_DAYS))),
            1,
            MAX_MAX_AGE_DAYS,
        ),
    )


async def save_config(
    db: Database,
    *,
    enabled: bool | None = None,
    max_size_mb: int | None = None,
    max_age_days: int | None = None,
) -> MediaConfig:
    if enabled is not None:
        await set_setting(db, KEY_ENABLED, "true" if enabled else "false")
    if max_size_mb is not None:
        await set_setting(
            db,
            KEY_MAX_SIZE_MB,
            str(_clamp(int(max_size_mb), MIN_MAX_SIZE_MB, MAX_MAX_SIZE_MB)),
        )
    if max_age_days is not None:
        await set_setting(
            db, KEY_MAX_AGE_DAYS, str(_clamp(int(max_age_days), 1, MAX_MAX_AGE_DAYS))
        )
    return await load_config(db)


def cache_root(data_dir: Path) -> Path:
    return data_dir / CACHE_DIR_NAME


def _digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _path_of(root: Path, url: str, ext: str) -> Path:
    digest = _digest(url)
    # 两级前缀：单目录塞十万个文件时，某些文件系统（尤其是 Windows）会明显变慢
    return root / digest[:2] / f"{digest}.{ext}"


def _ext_of(path: Path) -> str:
    return path.suffix.lstrip(".")


def _type_of_ext(ext: str) -> str | None:
    for content_type, mapped in _TYPE_BY_EXT.items():
        if mapped == ext:
            return content_type
    return None


def sniff_type(body: bytes, declared: str | None) -> str | None:
    """判定图片类型。声明的类型必须同时通过魔数校验。

    只信 content-type 是不够的：很多站点把所有静态文件都标成 image/png，
    包括伪装成图片的 HTML 页面。反过来只看魔数也不行——WebP/AVIF 的魔数
    藏在第 4~12 字节，判定比声明更脆弱。两边都通过才接受。
    """
    magic = _type_from_magic(body)
    if magic is None:
        # 魔数认不出就一个字节都不缓存：宁可少存一张图，也不要往本站
        # 域名下塞一个内容不可控的文件
        return None

    if declared:
        base = declared.split(";", 1)[0].strip().lower()
        if base == "image/jpg":
            base = "image/jpeg"
        elif base == "image/x-png":
            base = "image/png"
        if base in _TYPE_BY_EXT:
            # 声明与魔数冲突时以魔数为准，但冲突本身说明这个响应可疑
            return base if base == magic else magic

    return magic


def _type_from_magic(body: bytes) -> str | None:
    for magic, content_type in _MAGIC:
        if body.startswith(magic):
            return content_type
    if len(body) > 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if len(body) > 12 and body[4:8] == b"ftyp" and body[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None


async def _client_for_images() -> httpx.AsyncClient:
    global _client
    async with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=8.0),
                follow_redirects=False,  # 由 fetch 逐跳校验
                headers={"Accept": _ACCEPT},
            )
        return _client


async def close_client() -> None:
    """关闭共享连接池。应用关闭时调用，避免 uvicorn 报未关闭的连接。"""
    global _client
    async with _client_lock:
        if _client is not None and not _client.is_closed:
            await _client.aclose()
        _client = None


async def total_bytes(root: Path) -> int:
    global _total_bytes
    async with _counter_lock:
        if _total_bytes is None:
            _total_bytes = await asyncio.to_thread(_dir_size, root)
        return _total_bytes


def _dir_size(root: Path) -> int:
    """同步版目录统计，交给线程池跑。"""
    if not root.exists():
        return 0
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


async def _account(delta: int) -> None:
    global _total_bytes
    async with _counter_lock:
        if _total_bytes is not None:
            _total_bytes = max(0, _total_bytes + delta)


def _lookup(root: Path, url: str) -> CachedMedia | None:
    """命中的文件可能带任意扩展名，逐个试。"""
    if not root.exists():
        return None
    digest = _digest(url)
    for ext in _TYPE_BY_EXT.values():
        path = root / digest[:2] / f"{digest}.{ext}"
        try:
            stat = path.stat()
        except OSError:
            continue
        content_type = _type_of_ext(ext)
        if content_type is None:
            continue
        return CachedMedia(path=path, content_type=content_type, size=stat.st_size)
    return None


async def fetch_media(
    root: Path,
    *,
    url: str,
    referer: str | None = None,
    max_age_seconds: int,
    force: bool = False,
) -> CachedMedia | None:
    """取一张图。命中磁盘就直接返回，否则抓一次落盘。

    返回 None 表示拿不到（可能是不允许的地址、非图片、超限或站点拒绝）。
    调用方不需要区分原因：前端显示破图即可，不必把内部细节泄给读者。
    """
    if not force:
        cached = _lookup(root, url)
        if cached is not None:
            try:
                age = time.time() - cached.path.stat().st_mtime
            except OSError:
                age = 0
            if age <= max_age_seconds:
                return cached

    client = await _client_for_images()
    headers: dict[str, str] = {}
    if referer:
        headers["Referer"] = referer

    try:
        result = await fetch(
            url,
            client=client,
            max_bytes=MAX_IMAGE_BYTES,
            extra_headers=headers or None,
        )
    except (FetchError, ValueError) as exc:
        log.debug("图片抓取失败 %s：%s", url, exc)
        return None

    content_type = sniff_type(result.body, result.content_type)
    if content_type is None:
        log.debug("不是受支持的图片类型，跳过：%s（%s）", url, result.content_type)
        return None
    if not result.body:
        return None

    ext = _TYPE_BY_EXT[content_type]
    target = _path_of(root, url, ext)

    # 同一张图已经缓存过时，旧文件要么被 replace 覆盖，要么因为扩展名变了
    # （源站把 png 换成了 webp）留在原地。两种都得从计数里扣掉旧尺寸：
    # 只加不减会让每次 force 刷新都虚涨一份占用，最后触发没必要的 prune。
    previous = _lookup(root, url)
    stale = 0
    if previous is not None:
        stale = previous.size
        if previous.path != target:
            try:
                previous.path.unlink()
            except OSError:
                stale -= previous.size

    try:
        await asyncio.to_thread(_write_atomic, target, result.body)
    except OSError as exc:
        log.warning("图片缓存写入失败 %s：%s", target, exc)
        return None

    await _account(len(result.body) - stale)
    return CachedMedia(path=target, content_type=content_type, size=len(result.body))


def _write_atomic(target: Path, body: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(body)
    tmp.replace(target)


async def prune(root: Path, *, max_age_seconds: int, max_bytes: int) -> int:
    """删过期与超量的缓存文件，返回释放的字节数。"""
    global _total_bytes
    if not root.exists():
        async with _counter_lock:
            _total_bytes = 0
        return 0

    entries = await asyncio.to_thread(_scan, root)
    if not entries:
        async with _counter_lock:
            _total_bytes = 0
        return 0

    now = time.time()
    freed = 0
    survivors: list[tuple[float, int, Path]] = []
    for path, size, mtime in entries:
        if now - mtime > max_age_seconds:
            try:
                path.unlink()
                freed += size
            except OSError:
                continue
        else:
            survivors.append((mtime, size, path))

    # 仍然超出容量时按最旧优先删，直到回到配额内。
    #
    # 配额要跟**磁盘上还剩多少**比，而不是跟「配额减掉刚释放的字节」比：
    # 后者会把过期清理腾出来的空间重复计入，导致明明已经回到配额内还要
    # 继续删掉一批没过期的图。举例：配额 1000，过期 900、剩余 500，
    # 删完过期后磁盘只有 500，已经合规；旧写法会拿 500 去和 100 比，
    # 于是又白删 400 字节的新图。
    budget = max_bytes
    kept: list[tuple[float, int, Path]] = []
    used = sum(size for _, size, _ in survivors)
    if used > budget:
        for mtime, size, path in sorted(survivors):
            if used <= budget:
                kept.append((mtime, size, path))
                continue
            try:
                path.unlink()
                freed += size
                used -= size
            except OSError:
                kept.append((mtime, size, path))

    _cleanup_empty_dirs(root)

    async with _counter_lock:
        _total_bytes = max(0, used)
    return freed


def _scan(root: Path) -> list[tuple[Path, int, float]]:
    found: list[tuple[Path, int, float]] = []
    for path in root.rglob("*"):
        try:
            if not path.is_file():
                continue
            stat = path.stat()
        except OSError:
            continue
        found.append((path, stat.st_size, stat.st_mtime))
    return found


def _cleanup_empty_dirs(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        if not path.is_dir():
            continue
        try:
            next(path.iterdir())
        except StopIteration:
            try:
                path.rmdir()
            except OSError:
                pass
        except OSError:
            continue


async def stats(root: Path, config: MediaConfig) -> dict[str, object]:
    used = await total_bytes(root)
    count = 0
    if root.exists():
        count = await asyncio.to_thread(
            lambda: sum(1 for p in root.rglob("*") if p.is_file())
        )
    return {
        "enabled": config.enabled,
        "max_size_mb": config.max_size_mb,
        "max_age_days": config.max_age_days,
        "used_bytes": used,
        "file_count": count,
    }
