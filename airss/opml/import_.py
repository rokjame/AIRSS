"""OPML 导入：把解析出来的条目逐条落成订阅。

逐条处理而不是整体事务，因为一次导入几十个源时，其中一两个地址失效
是常态。整体回滚会让用户"一个都导不进去，还不知道是哪个坏了"。

新源会真的抓一次：既校验了地址是否可用（spec 要求无效条目进失败清单），
也顺便拿到真实标题——OPML 里的 text 常是别人改过的名字。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from airss.feed.preview import PreviewError, preview
from airss.feed.store import create_feed, find_feed_by_url
from airss.feed.urls import URLError, normalize_url
from airss.opml.parse import OpmlEntry
from airss.reader.subscriptions import get_subscription, subscribe
from airss.store.db import Database

log = logging.getLogger(__name__)

# 并发上限：导入时对同一个站点可能连着几十个源，不限制会把自己打崩
IMPORT_CONCURRENCY = 4


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    failed: list[dict[str, str]] = field(default_factory=list)

    def fail(self, url: str, reason: str) -> None:
        self.failed.append({"url": url, "reason": reason})


async def import_entries(
    db: Database,
    *,
    user_id: int,
    entries: list[OpmlEntry],
    now: datetime,
    is_admin: bool,
    client: httpx.AsyncClient | None = None,
    resolver: object = None,
) -> ImportResult:
    """为用户导入订阅。

    公共池策展规则（spec public-catalog）下，member 只能建私有源；
    admin 导入的源进公共池。同一个地址已被建过就复用——这正是共享订阅
    想要的效果，而不是给每人复制一份。
    """
    result = ImportResult()
    semaphore = asyncio.Semaphore(IMPORT_CONCURRENCY)
    lock = asyncio.Lock()

    async def one(entry: OpmlEntry) -> None:
        async with semaphore:
            try:
                normalized = normalize_url(entry.url)
            except URLError as exc:
                async with lock:
                    result.fail(entry.url, f"地址无效：{exc}")
                return

            existing = await find_feed_by_url(db, normalized)
            if existing is not None:
                if existing.visibility == "private" and existing.owner_id != user_id:
                    async with lock:
                        result.fail(entry.url, "该地址已被其他用户的私有源占用")
                    return
                subscribed = await get_subscription(db, user_id, existing.id) is not None
                # 下架的公共源不再接受新订阅（spec public-catalog）。
                # 已订阅者重新导入时按"已存在"跳过，不该报成失败。
                if existing.visibility == "public" and not existing.listed and not subscribed and not is_admin:
                    async with lock:
                        result.fail(entry.url, "该源已下架，无法添加")
                    return
                if subscribed:
                    async with lock:
                        result.skipped += 1
                    return
                await subscribe(
                    db, user_id=user_id, feed_id=existing.id, category=entry.category, now=now
                )
                async with lock:
                    result.imported += 1
                return

            # 新源先抓一次，确认它真的可用
            try:
                probe = await preview(
                    entry.url, client=client, resolver=resolver
                )
            except PreviewError as exc:
                async with lock:
                    result.fail(entry.url, str(exc))
                return

            try:
                feed = await create_feed(
                    db,
                    # url 存原始地址：刷新时抓的是它，改写协议会让自建的
                    # HTTP 源永远连不上。url_normalized 才是去重用的规范形式。
                    url=entry.url,
                    url_normalized=probe.url_normalized,
                    title=probe.title or entry.title,
                    link=probe.link or entry.html_url,
                    source_type="rss",
                    source_config={},
                    visibility="public" if is_admin else "private",
                    owner_id=None if is_admin else user_id,
                    now=now,
                    image_url=probe.image_url,
                    description=probe.description,
                )
            except Exception as exc:  # noqa: BLE001 - 单条失败必须被隔离
                async with lock:
                    result.fail(entry.url, f"创建源失败：{exc}")
                return

            await subscribe(
                db, user_id=user_id, feed_id=feed.id, category=entry.category, now=now
            )
            async with lock:
                result.imported += 1

    await asyncio.gather(*(one(entry) for entry in entries))
    return result
