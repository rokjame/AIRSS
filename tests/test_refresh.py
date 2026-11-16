"""抓取全链路集成测试：抓 → 解析 → 入库 → 计数 → 调度决策。"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from airss.feed.refresh import recent_publish_times, refresh_feed
from airss.feed.store import create_feed, get_feed
from airss.feed.urls import normalize_url
from tests.fixtures_feeds import BROKEN_XML, HTML_PAGE, RSS_2
from tests.test_ssrf import fake_resolver

RESOLVER = fake_resolver({"example.com": ["93.184.216.34"]})


def transport(body: str, *, status: int = 200, content_type: str = "application/rss+xml"):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body.encode(), headers={"content-type": content_type})

    return httpx.MockTransport(handler)


async def seed_feed(db, clock, url="https://example.com/feed", **kwargs) -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=normalize_url(url),
        title="待更新",
        link=None,
        source_type=kwargs.get("source_type", "rss"),
        source_config=kwargs.get("source_config", {}),
        visibility="public",
        owner_id=None,
        now=clock.now(),
    )
    return feed.id


async def test_full_pipeline_inserts_articles(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport(RSS_2)) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is True
    assert outcome.inserted > 0
    assert outcome.error is None

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.last_error is None
    assert feed.failure_count == 0
    assert feed.last_success_at is not None
    assert feed.title != "待更新"

    row = await db.fetch_one("SELECT COUNT(*) AS n FROM articles WHERE feed_id = ?", (feed_id,))
    assert row is not None and row["n"] == outcome.inserted


async def test_second_refresh_adds_nothing(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport(RSS_2)) as client:
        first = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        clock.advance(hours=1)
        second = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert first.inserted > 0
    assert second.inserted == 0
    assert second.updated == first.inserted


async def test_failure_is_recorded_and_count_increases(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport("", status=500)) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is False
    assert outcome.error is not None

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.failure_count == 1
    assert "服务器错误" in (feed.last_error or "")


async def test_repeated_failures_accumulate_and_push_next_refresh(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport("", status=503)) as client:
        for _ in range(3):
            clock.advance(minutes=1)
            await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.failure_count == 3

    from airss.store.clock import from_iso

    assert feed.next_refresh_at is not None
    delay = from_iso(feed.next_refresh_at) - clock.now()
    assert delay >= timedelta(minutes=29)


async def test_success_after_failure_resets_counter(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport("", status=500)) as bad:
        await refresh_feed(db, feed_id, now=clock, client=bad, resolver=RESOLVER)
    async with httpx.AsyncClient(transport=transport(RSS_2)) as good:
        clock.advance(minutes=5)
        outcome = await refresh_feed(db, feed_id, now=clock, client=good, resolver=RESOLVER)

    assert outcome.ok is True
    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.failure_count == 0
    assert feed.last_error is None


async def test_not_modified_is_success(db, clock):
    feed_id = await seed_feed(db, clock)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(304)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is True
    assert outcome.not_modified is True
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.failure_count == 0


async def test_html_response_is_parse_failure(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport(HTML_PAGE, content_type="text/html")) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is False
    assert "解析失败" in (outcome.error or "")


async def test_broken_xml_is_tolerated(db, clock):
    """真实的源经常有未转义的 & —— feedparser 能救回来就救，不该判失败。"""
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport(BROKEN_XML)) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is True
    assert outcome.inserted == 1


async def test_empty_body_is_parse_failure(db, clock):
    feed_id = await seed_feed(db, clock)

    async with httpx.AsyncClient(transport=transport("")) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is False
    assert "解析失败" in (outcome.error or "")


async def test_adaptive_interval_uses_real_dates(db, clock):
    """有足够历史后，间隔应反映真实发布频率而不是默认值。"""
    from airss.feed.schedule import DEFAULT_INTERVAL
    from airss.feed.schedule import refresh_interval

    feed_id = await seed_feed(db, clock)
    async with httpx.AsyncClient(transport=transport(RSS_2)) as client:
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    published = await recent_publish_times(db, feed_id, now=clock)
    # 样例源只有少量文章，不足以推断，应退回默认值
    assert refresh_interval(published) == DEFAULT_INTERVAL


async def test_inexact_timestamps_are_excluded_from_interval(db, clock):
    feed_id = await seed_feed(db, clock)
    async with httpx.AsyncClient(transport=transport(RSS_2)) as client:
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    await db.execute("UPDATE articles SET published_exact = 0 WHERE feed_id = ?", (feed_id,))
    assert await recent_publish_times(db, feed_id, now=clock) == []


async def test_xpath_source_end_to_end(db, clock):
    from tests.fixtures_xpath import BLOG_HTML, CONFIG

    feed_id = await seed_feed(
        db, clock, url="https://example.com/blog", source_type="xpath", source_config=CONFIG
    )
    async with httpx.AsyncClient(transport=transport(BLOG_HTML, content_type="text/html")) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert outcome.ok is True
    assert outcome.inserted > 0


async def test_missing_feed_returns_error(db, clock):
    outcome = await refresh_feed(db, 999999, now=clock)
    assert outcome.ok is False
    assert outcome.error == "源不存在"


async def test_new_article_ids_match_insert_count(db, clock):
    feed_id = await seed_feed(db, clock)
    async with httpx.AsyncClient(transport=transport(RSS_2)) as client:
        outcome = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert len(outcome.new_article_ids) == outcome.inserted
    rows = await db.fetch_all(
        "SELECT id FROM articles WHERE feed_id = ? ORDER BY id", (feed_id,)
    )
    assert sorted(outcome.new_article_ids) == [int(row["id"]) for row in rows]


async def test_validators_are_stored_and_sent_next_time(db, clock):
    """第一次抓取存下 ETag/Last-Modified，第二次必须带上，且 304 要短路。"""
    feed_id = await seed_feed(db, clock)
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({k.lower(): v for k, v in request.headers.items()})
        if len(seen) == 1:
            return httpx.Response(
                200,
                content=RSS_2.encode(),
                headers={
                    "content-type": "application/rss+xml",
                    "etag": '"v1"',
                    "last-modified": "Mon, 09 Mar 2026 10:00:00 GMT",
                },
            )
        return httpx.Response(304)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        clock.advance(hours=1)
        second = await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert first.inserted > 0
    assert second.not_modified is True
    # 第一次没有校验器可带
    assert "if-none-match" not in seen[0]
    assert "if-modified-since" not in seen[0]
    # 第二次两个头都带上了
    assert seen[1]["if-none-match"] == '"v1"'
    assert seen[1]["if-modified-since"] == "Mon, 09 Mar 2026 10:00:00 GMT"


async def test_not_modified_keeps_existing_validators(db, clock):
    """304 响应通常不回带 ETag，不能因此把旧校验器清空，否则条件请求只生效一次。"""
    feed_id = await seed_feed(db, clock)
    calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append({k.lower(): v for k, v in request.headers.items()})
        if len(calls) == 1:
            return httpx.Response(
                200,
                content=RSS_2.encode(),
                headers={"content-type": "application/rss+xml", "etag": '"v1"'},
            )
        return httpx.Response(304)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        clock.advance(hours=1)
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        clock.advance(hours=1)
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    assert calls[2]["if-none-match"] == '"v1"'
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.etag == '"v1"'


async def test_new_validators_replace_old_ones(db, clock):
    """源换了 ETag 时要覆盖旧值，否则会一直拿着过期校验器。"""
    feed_id = await seed_feed(db, clock)
    tags = ['"v1"', '"v2"']

    def handler(request: httpx.Request) -> httpx.Response:
        tag = tags.pop(0) if tags else '"v3"'
        return httpx.Response(
            200,
            content=RSS_2.encode(),
            headers={"content-type": "application/rss+xml", "etag": tag},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        clock.advance(hours=1)
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.etag == '"v2"'


async def test_failure_keeps_validators_for_retry(db, clock):
    """抓取失败不该丢掉校验器：重试成功时还能直接换 304。"""
    feed_id = await seed_feed(db, clock)
    state = {"fail": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["fail"]:
            return httpx.Response(500)
        return httpx.Response(
            200,
            content=RSS_2.encode(),
            headers={"content-type": "application/rss+xml", "etag": '"keep"'},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)
        state["fail"] = True
        clock.advance(hours=1)
        await refresh_feed(db, feed_id, now=clock, client=client, resolver=RESOLVER)

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.failure_count == 1
    assert feed.etag == '"keep"'


async def test_script_source_parses_stdout(db, clock, tmp_path):
    """脚本源不走 HTTP：脚本的 stdout 就是正文，直接解析入库。"""
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "feed.py").write_text(
        "print('''<?xml version=\"1.0\"?><rss version=\"2.0\"><channel>"
        "<title>脚本源</title>"
        "<item><title>甲</title><link>https://example.com/a</link></item>"
        "<item><title>乙</title><link>https://example.com/b</link></item>"
        "</channel></rss>''')",
        encoding="utf-8",
    )
    feed_id = await seed_feed(
        db, clock, source_type="script", source_config={"script": "feed.py"}
    )

    outcome = await refresh_feed(db, feed_id, now=clock, data_dir=tmp_path)

    assert outcome.ok is True
    assert outcome.inserted == 2
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.title == "脚本源"


async def test_script_source_without_data_dir_fails(db, clock):
    feed_id = await seed_feed(
        db, clock, source_type="script", source_config={"script": "feed.py"}
    )

    outcome = await refresh_feed(db, feed_id, now=clock)

    assert outcome.ok is False
    assert outcome.error is not None and "数据目录" in outcome.error
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.last_error is not None


async def test_script_failure_is_recorded_not_raised(db, clock, tmp_path):
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "bad.py").write_text("raise SystemExit(2)", encoding="utf-8")
    feed_id = await seed_feed(
        db, clock, source_type="script", source_config={"script": "bad.py"}
    )

    outcome = await refresh_feed(db, feed_id, now=clock, data_dir=tmp_path)

    assert outcome.ok is False
    assert outcome.error is not None and "脚本源" in outcome.error
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.failure_count == 1


async def test_script_source_emits_json_entries(db, clock, tmp_path):
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "json.py").write_text(
        "print('''[{\"title\":\"甲\",\"url\":\"https://example.com/a\"}]''')",
        encoding="utf-8",
    )
    feed_id = await seed_feed(
        db, clock, source_type="script", source_config={"script": "json.py"}
    )

    outcome = await refresh_feed(db, feed_id, now=clock, data_dir=tmp_path)

    assert outcome.ok is True
    assert outcome.inserted == 1
