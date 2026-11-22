"""后台补抓正文的测试。

全部用假 `fetch_full_content` 替换真实网络，只验证「挑谁」和「限量」。
真实抓取的成功/失败路径已经由 tests/test_content.py 覆盖。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from airss.feed import backfill as backfill_mod
from airss.feed.backfill import Backfill, pending_article_ids
from airss.feed.content import fetch_full_content, save_content_error
from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.store import settings_schema
from airss.store.db import Database


_feed_seq = 0


async def make_article(
    db: Database, clock, *, url: str | None = "https://example.com/post", guid: str = "g"
) -> int:
    """建一个源并塞一篇文章。

    源 URL 必须每次不同（`feeds.url_normalized` 有唯一约束），否则同一个用例
    里建第二个源就会撞库；文章 URL 反而可以重复，去重靠 guid。
    """
    global _feed_seq
    _feed_seq += 1
    feed = await create_feed(
        db,
        url=f"https://example.com/feed{_feed_seq}",
        url_normalized=normalize_url(f"https://example.com/feed{_feed_seq}"),
        title="源",
        link=None,
        source_type="rss",
        source_config={},
        visibility="public",
        owner_id=None,
        now=clock.now(),
    )
    loaded = await get_feed(db, feed.id)
    assert loaded is not None
    entry = RawEntry(title="文章", url=url, guid=guid) if url else RawEntry(title="文章", guid=guid)
    result = await save_entries(db, loaded, [entry], now=clock.now())
    return result.new_article_ids[0]


async def add_content(
    db: Database, article_id: int, *, source: str, html: str = "<p>已有的</p>", error: str | None = None
) -> None:
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, error, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00.000000Z')",
        (article_id, html, "已有的", source, error),
    )


@pytest.fixture(autouse=True)
async def backfill_on(db: Database) -> None:
    """默认打开开关；关掉开关的用例自己改。"""
    await settings_schema.write(db, {settings_schema.FULLTEXT_BACKFILL.key: True})


async def test_pending_picks_articles_without_any_content(db: Database, clock) -> None:
    missing = await make_article(db, clock, guid="a")
    assert await pending_article_ids(db, limit=10) == [missing]


async def test_pending_picks_excerpt_but_not_fetched_or_feed(db: Database, clock) -> None:
    excerpt = await make_article(db, clock, guid="a")
    await add_content(db, excerpt, source="excerpt")

    from_feed = await make_article(db, clock, guid="b")
    await add_content(db, from_feed, source="feed")

    fetched = await make_article(db, clock, guid="c")
    await add_content(db, fetched, source="fetch")

    assert await pending_article_ids(db, limit=10) == [excerpt]


async def test_pending_skips_articles_without_url(db: Database, clock) -> None:
    await make_article(db, clock, url=None, guid="a")
    assert await pending_article_ids(db, limit=10) == []


async def test_pending_skips_previous_failures(db: Database, clock) -> None:
    ok = await make_article(db, clock, guid="a")
    failed = await make_article(db, clock, guid="b")
    await add_content(db, failed, source="excerpt", error="网络请求失败", html="", )

    # 失败记录既是 source='excerpt' 又有 error，必须被排除
    assert await pending_article_ids(db, limit=10) == [ok]


async def test_pending_respects_limit_and_newest_first(db: Database, clock) -> None:
    ids = [await make_article(db, clock, guid=f"g{i}") for i in range(5)]
    picked = await pending_article_ids(db, limit=3)
    assert len(picked) == 3
    # 同一时间入库时按 id 倒序，最新的在前
    assert picked == sorted(ids, reverse=True)[:3]


async def test_run_once_fills_batch_and_returns_count(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = [await make_article(db, clock, guid=f"g{i}") for i in range(3)]
    calls: list[int] = []

    async def fake_fetch(database, article_id, *, now, force=False, client=None, resolver=None):  # noqa: ANN001, ANN202
        calls.append(article_id)
        await add_content(database, article_id, source="fetch")
        return {"html": "<p>正文</p>", "text": "正文", "source": "fetch"}

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", fake_fetch)

    filled = await Backfill(db, clock).run_once()

    assert filled == 3
    assert sorted(calls) == sorted(ids)


async def test_run_once_does_nothing_when_setting_is_off(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_article(db, clock)
    await settings_schema.write(db, {settings_schema.FULLTEXT_BACKFILL.key: False})

    async def boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("开关关闭时不应该抓取")

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", boom)

    assert await Backfill(db, clock).run_once() == 0


async def test_run_once_respects_batch_size(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(5):
        await make_article(db, clock, guid=f"g{i}")
    calls: list[int] = []

    async def fake_fetch(database, article_id, *, now, force=False, client=None, resolver=None):  # noqa: ANN001, ANN202
        calls.append(article_id)
        await add_content(database, article_id, source="fetch")
        return {"html": "<p>正文</p>", "text": "正文", "source": "fetch"}

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", fake_fetch)

    assert await Backfill(db, clock, batch=2).run_once() == 2
    assert len(calls) == 2


async def test_failure_leaves_a_record_so_it_is_not_picked_again(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    article_id = await make_article(db, clock)

    async def broken(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("站点挂了")

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", broken)

    assert await Backfill(db, clock).run_once() == 0
    # 留了失败记录，下一轮不会再挑它（否则会形成重试风暴）
    assert await pending_article_ids(db, limit=10) == []


async def test_one_failure_does_not_stop_the_batch(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = await make_article(db, clock, guid="bad")
    good = await make_article(db, clock, guid="good")

    async def fake_fetch(database, article_id, *, now, force=False, client=None, resolver=None):  # noqa: ANN001, ANN202
        if article_id == bad:
            raise RuntimeError("站点挂了")
        await add_content(database, article_id, source="fetch")
        return {"html": "<p>正文</p>", "text": "正文", "source": "fetch"}

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", fake_fetch)

    assert await Backfill(db, clock).run_once() == 1


async def test_run_once_is_not_reentrant(db: Database, clock, monkeypatch: pytest.MonkeyPatch) -> None:
    await make_article(db, clock)
    gate = asyncio.Event()
    started = asyncio.Event()

    async def slow_fetch(database, article_id, *, now, force=False, client=None, resolver=None):  # noqa: ANN001, ANN202
        started.set()
        await gate.wait()
        await add_content(database, article_id, source="fetch")
        return {"html": "<p>正文</p>", "text": "正文", "source": "fetch"}

    monkeypatch.setattr(backfill_mod.feed_content, "fetch_full_content", slow_fetch)

    backfill = Backfill(db, clock)
    first = asyncio.create_task(backfill.run_once())
    await started.wait()
    # 上一轮还在跑时，第二次调用必须立刻返回 0，而不是再抓一遍
    assert await backfill.run_once() == 0
    gate.set()
    assert await first == 1


async def test_real_fetch_failure_is_recorded(db: Database, clock) -> None:
    """不打桩：走真实 fetch_full_content，用 MockTransport 让它失败。"""
    article_id = await make_article(db, clock)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_full_content(
            db, article_id, now=clock, client=client, resolver=_resolver()
        )

    row = await db.fetch_one(
        "SELECT source, error FROM article_contents WHERE article_id = ?", (article_id,)
    )
    assert row is not None
    assert row["error"]
    assert await pending_article_ids(db, limit=10) == []


def _resolver():
    from tests.test_ssrf import fake_resolver

    return fake_resolver({"example.com": ["93.184.216.34"]})


async def test_save_content_error_is_idempotent(db: Database, clock) -> None:
    article_id = await make_article(db, clock)
    await save_content_error(db, article_id, error="第一次", now=clock)
    await save_content_error(db, article_id, error="第二次", now=clock)
    row = await db.fetch_one(
        "SELECT error FROM article_contents WHERE article_id = ?", (article_id,)
    )
    assert row is not None
    assert row["error"] == "第二次"
