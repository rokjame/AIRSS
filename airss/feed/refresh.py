"""一次完整抓取的编排：取源 → HTTP → 解析 → 入库 → 记录结果。

这里只做单源的"抓一次"，不含调度（什么时候抓由调度器决定）。
把"抓一次"独立出来，是为了让它能被手动刷新、预览、定时器三条路径复用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from airss.feed import scripts, store
from airss.feed.fetch import fetch
from airss.feed.model import FeedFormatError, ParsedFeed
from airss.feed.schedule import next_refresh_time
from airss.feed.source import TYPE_SCRIPT, ParseRequest, build_source
from airss.reader import activity
from airss.reader import changes as reader_changes
from airss.store.clock import Clock, from_iso, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 估算发布频率时回看多少天
SAMPLE_DAYS = 30


@dataclass(frozen=True)
class RefreshOutcome:
    feed_id: int
    ok: bool
    inserted: int = 0
    updated: int = 0
    error: str | None = None
    not_modified: bool = False
    new_article_ids: list[int] = field(default_factory=list)


async def refresh_feed(
    db: Database,
    feed_id: int,
    *,
    now: Clock,
    client: httpx.AsyncClient | None = None,
    resolver: object = None,
    data_dir: Path | None = None,
) -> RefreshOutcome:
    """抓一次源。

    `data_dir` 只有脚本源用得上：脚本按约定放在 `<data_dir>/scripts/` 下，
    没有它就无法定位脚本，此时脚本源会明确失败而不是悄悄跳过。
    """
    feed = await store.get_feed(db, feed_id)
    if feed is None:
        return RefreshOutcome(feed_id=feed_id, ok=False, error="源不存在")

    if feed.source_type == TYPE_SCRIPT:
        return await _refresh_script(db, feed, now=now, data_dir=data_dir)

    try:
        result = await fetch(
            feed.url,
            client=client,
            resolver=resolver,
            etag=feed.etag,
            last_modified=feed.last_modified,
        )
    except Exception as exc:  # noqa: BLE001 - 抓取失败必须落到 feeds.last_error 而不是冒泡
        return await _fail(db, feed, error=str(exc) or "抓取失败", now=now)

    if result.status == 304:
        # 内容没变，仍算一次成功：清零失败计数、推迟下次刷新。
        # 校验器沿用旧值——304 响应不一定回带 ETag，此时用响应里的空值覆盖
        # 会让下一次请求重新变成全量抓取，条件请求就白做了。
        await store.record_fetch_success(
            db,
            feed_id,
            now=now.now(),
            next_refresh_at=await _next_time(db, feed, now, failure_count=0),
            etag=feed.etag,
            last_modified=feed.last_modified,
        )
        return RefreshOutcome(feed_id=feed_id, ok=True, not_modified=True)

    try:
        parsed = _parse(
            feed.source_type,
            result.body,
            result.content_type,
            result.final_url,
            feed.source_config,
        )
    except FeedFormatError as exc:
        return await _fail(db, feed, error=f"解析失败：{exc}", now=now)

    return await _store(
        db,
        feed,
        parsed,
        now=now,
        etag=result.etag,
        last_modified=result.last_modified,
    )


async def _refresh_script(
    db: Database, feed: store.Feed, *, now: Clock, data_dir: Path | None
) -> RefreshOutcome:
    """脚本源：跑脚本拿输出，不发 HTTP 请求。

    校验器保持原样——脚本源没有条件请求这回事，但也不能把它清空，
    万一以后源类型变了还能用上。
    """
    if data_dir is None:
        return await _fail(db, feed, error="脚本源缺少数据目录，无法定位脚本", now=now)

    try:
        body = await scripts.run(data_dir, feed.source_config)
    except scripts.ScriptError as exc:
        return await _fail(db, feed, error=f"脚本源执行失败：{exc}", now=now)

    try:
        parsed = build_source(TYPE_SCRIPT).parse(
            ParseRequest(body=body, content_type="", url=feed.url), feed.source_config
        )
    except FeedFormatError as exc:
        return await _fail(db, feed, error=f"解析失败：{exc}", now=now)

    return await _store(
        db,
        feed,
        parsed,
        now=now,
        etag=feed.etag,
        last_modified=feed.last_modified,
    )


async def _store(
    db: Database,
    feed: store.Feed,
    parsed: ParsedFeed,
    *,
    now: Clock,
    etag: str | None,
    last_modified: str | None,
) -> RefreshOutcome:
    save = await store.save_entries(db, feed, parsed.entries, now=now.now())
    await store.update_feed_metadata(
        db,
        feed.id,
        title=parsed.title,
        link=parsed.link,
        image_url=parsed.image_url,
        description=parsed.description,
    )
    await store.record_fetch_success(
        db,
        feed.id,
        now=now.now(),
        next_refresh_at=await _next_time(db, feed, now, failure_count=0),
        etag=etag,
        last_modified=last_modified,
    )
    if feed.failure_count >= activity.FAILURE_NOTIFY_AT:
        # 之前已经提醒过「连续失败」，现在恢复了得说一声，
        # 否则用户会一直以为这个源还是坏的。
        await _notify(
            db,
            feed.id,
            kind=activity.KIND_FEED_RECOVERED,
            level=activity.LEVEL_INFO,
            title=f"「{feed.title or feed.url}」已恢复",
            detail="这个源重新抓取成功了。",
            now=now,
        )

    return RefreshOutcome(
        feed_id=feed.id,
        ok=True,
        inserted=save.inserted,
        updated=save.updated,
        new_article_ids=save.new_article_ids,
    )


def _parse(
    source_type: str, body: bytes, content_type: str, url: str, config: dict[str, object]
) -> ParsedFeed:
    source = build_source(source_type)
    return source.parse(ParseRequest(body=body, content_type=content_type, url=url), config)


async def _fail(db: Database, feed: store.Feed, *, error: str, now: Clock) -> RefreshOutcome:
    failure_count = feed.failure_count + 1
    log.info("源 %s 抓取失败（连续 %d 次）：%s", feed.id, failure_count, error)
    await store.record_fetch_failure(
        db,
        feed.id,
        now=now.now(),
        error=error,
        failure_count=failure_count,
        next_refresh_at=await _next_time(db, feed, now, failure_count=failure_count),
    )
    # 第一次失败多半是网络抖动，刷新一下就好；连续到第三次还没成功，
    # 才值得提醒人去检查源地址。之后每失败一次不再重复提醒。
    if failure_count == activity.FAILURE_NOTIFY_AT:
        await _notify(
            db,
            feed.id,
            kind=activity.KIND_FEED_FAILURE,
            level=activity.LEVEL_WARNING,
            title=f"「{feed.title or feed.url}」连续抓取失败",
            detail=f"已连续 {failure_count} 次失败，最后一次错误：{error}",
            now=now,
        )
    return RefreshOutcome(feed_id=feed.id, ok=False, error=error)


async def _notify(
    db: Database,
    feed_id: int,
    *,
    kind: str,
    level: str,
    title: str,
    detail: str,
    now: Clock,
) -> None:
    """给这个源的所有订阅者各记一条通知。

    失败与恢复都只通知实际订阅了它的人：公共源被一百个人订着，
    抓挂了是这一百个人的事，与没订阅它的人无关。
    """
    try:
        user_ids = await reader_changes.subscribers_of_feeds(db, [feed_id])
        if not user_ids:
            return
        await activity.record(
            db,
            user_ids=user_ids,
            kind=kind,
            level=level,
            title=title,
            detail=detail,
            link="/subscriptions",
            now=now.now(),
            coalesce=True,
        )
    except Exception:  # noqa: BLE001 - 通知失败不能让抓取结果变成失败
        log.exception("源 %s 的通知写入失败", feed_id)



async def _next_time(
    db: Database, feed: store.Feed, now: Clock, *, failure_count: int
) -> datetime:
    # 手工设置了固定间隔的源不需要查历史，省一次读
    if feed.refresh_override:
        return next_refresh_time(
            now.now(), failure_count=failure_count, published_times=[], override_minutes=feed.refresh_override
        )
    published = await recent_publish_times(db, feed.id, now=now)
    return next_refresh_time(
        now.now(),
        failure_count=failure_count,
        published_times=published,
        override_minutes=feed.refresh_override,
    )


async def recent_publish_times(
    db: Database, feed_id: int, *, now: Clock, days: int = SAMPLE_DAYS
) -> list[datetime]:
    """取源近期发布时间，供自适应间隔估算使用。

    只取 published_exact=1 的——用抓取时刻填出来的假时间会让间隔变成
    "每次刷新就是一批同时间的文章"，估出来的间隔没有意义。
    """
    since = to_iso(now.now() - timedelta(days=days))
    rows = await db.fetch_all(
        """
        SELECT published_at FROM articles
        WHERE feed_id = ? AND published_exact = 1 AND published_at >= ?
        """,
        (feed_id, since),
    )
    return [from_iso(str(row["published_at"])) for row in rows]
