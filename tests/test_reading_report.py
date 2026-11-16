"""阅读报告：素材装配与模型输出校验。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from airss.ai import report
from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader.state import mark_read
from airss.reader.subscriptions import subscribe
from airss.store.clock import to_iso

ISO = "2026-01-01T00:00:00.000000Z"


async def make_user(db, email="a@e.com") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), ISO),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db, clock, url="https://example.com/feed", title="源") -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=normalize_url(url),
        title=title,
        link=None,
        source_type="rss",
        source_config={},
        visibility="public",
        owner_id=None,
        now=clock.now(),
    )
    return feed.id


async def add_articles(db, clock, feed_id: int, count: int) -> list[int]:
    feed = await get_feed(db, feed_id)
    assert feed is not None
    result = await save_entries(
        db,
        feed,
        [
            RawEntry(title=f"文章{i}", url=f"https://example.com/{feed_id}/{i}")
            for i in range(count)
        ],
        now=clock.now(),
    )
    return result.new_article_ids


def _page(*source_ids: int) -> list[report.Source]:
    return [
        report.Source(
            id=i,
            article_id=100 + i,
            title=f"标题{i}",
            url=f"https://example.com/{i}",
            feed="源",
            kind=report.KIND_CACHED,
            characters=2000,
            excerpt=f"正文{i}",
            truncated=False,
        )
        for i in source_ids
    ]


def _valid(**overrides) -> str:
    payload = {
        "overview": "这两周读了分布式相关的一组文章。",
        "topics": [
            {
                "title": "一致性与共识",
                "summary": "几篇都在讨论副本之间如何达成一致。",
                "source_ids": [1, 2],
            }
        ],
        "reading_order": [{"source_id": 1, "reason": "先建立概念基础"}],
        "caveats": ["其中一篇只有摘要"],
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


# ---------- 预算 ----------


def test_budget_shrinks_with_more_articles():
    assert report._per_article_budget(1) == report.PER_ARTICLE_CHARS
    assert report._per_article_budget(20) == 1600
    assert report._per_article_budget(0) == 0


def test_budget_never_falls_below_floor():
    assert report._per_article_budget(500) == report.MIN_ARTICLE_CHARS


# ---------- 素材装配 ----------


async def test_load_sources_prefers_cached_text(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '', ?, 'fetch', ?)",
        (ids[0], "缓存正文" * 100, ISO),
    )

    sources = await report.load_sources(db, user_id=user_id, article_ids=ids)
    assert len(sources) == 1
    assert sources[0].kind == report.KIND_CACHED
    assert sources[0].excerpt.startswith("缓存正文")


async def test_load_sources_falls_back_to_html(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, NULL, 'fetch', ?)",
        (ids[0], "<p>来自 HTML 的正文</p>", ISO),
    )

    sources = await report.load_sources(db, user_id=user_id, article_ids=ids)
    assert sources[0].kind == report.KIND_CACHED
    assert "来自 HTML 的正文" in sources[0].excerpt
    assert "<p>" not in sources[0].excerpt


async def test_load_sources_uses_rss_summary_when_no_body(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    feed = await get_feed(db, feed_id)
    assert feed is not None
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    result = await save_entries(
        db,
        feed,
        [
            RawEntry(
                title="只有摘要",
                url="https://example.com/only-summary",
                summary="这是 RSS 里给的摘要。",
            )
        ],
        now=clock.now(),
    )

    sources = await report.load_sources(
        db, user_id=user_id, article_ids=result.new_article_ids
    )
    assert sources[0].kind == report.KIND_RSS_EXCERPT
    assert "RSS" in sources[0].excerpt


async def test_load_sources_skips_articles_without_body(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    sources = await report.load_sources(db, user_id=user_id, article_ids=ids)
    assert sources == []


async def test_load_sources_truncates_and_flags(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '', ?, 'fetch', ?)",
        (ids[0], "长" * 20_000, ISO),
    )

    sources = await report.load_sources(db, user_id=user_id, article_ids=ids)
    assert sources[0].truncated is True
    assert len(sources[0].excerpt) <= report.PER_ARTICLE_CHARS
    # characters 记的是原始长度，不是截断后的
    assert sources[0].characters == 20_000


async def test_load_sources_renumbers_from_one(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 3)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    for article_id in ids:
        await db.execute(
            "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
            "VALUES (?, '', '正文', 'fetch', ?)",
            (article_id, ISO),
        )

    sources = await report.load_sources(db, user_id=user_id, article_ids=ids)
    assert [s.id for s in sources] == [1, 2, 3]


async def test_load_sources_hides_other_users_articles(db, clock):
    owner = await make_user(db, "owner@e.com")
    other = await make_user(db, "other@e.com")
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=owner, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=other, feed_id=feed_id, now=clock.now())
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '', '正文', 'fetch', ?)",
        (ids[0], ISO),
    )
    # 私有源的订阅者才能读到；other 虽订阅了但源转私有后没有权限
    await db.execute(
        "UPDATE feeds SET visibility = 'private', owner_id = ? WHERE id = ?",
        (owner, feed_id),
    )

    assert await report.load_sources(db, user_id=owner, article_ids=ids) != []
    assert await report.load_sources(db, user_id=other, article_ids=ids) == []


# ---------- 请求装配 ----------


def test_build_request_marks_excerpt_and_truncation():
    sources = [
        report.Source(
            id=1,
            article_id=1,
            title="全文",
            url=None,
            feed="源",
            kind=report.KIND_CACHED,
            characters=100,
            excerpt="正文",
            truncated=True,
        ),
        report.Source(
            id=2,
            article_id=2,
            title="摘要",
            url=None,
            feed="源",
            kind=report.KIND_RSS_EXCERPT,
            characters=20,
            excerpt="摘要",
            truncated=False,
        ),
    ]
    values, fingerprint = report.build_request(sources, period_label="本周")
    assert values["period"] == "本周"
    assert values["count"] == "2"
    assert "（摘要）" in values["sources"]
    assert "已截断" in values["sources"]
    assert "本周" in fingerprint


def test_build_request_changes_fingerprint_with_kind():
    base = _page(1)
    values_a, fp_a = report.build_request(base, period_label="本周")
    swapped = [
        report.Source(
            id=1,
            article_id=101,
            title="标题1",
            url="https://example.com/1",
            feed="源",
            kind=report.KIND_RSS_EXCERPT,
            characters=2000,
            excerpt="正文1",
            truncated=False,
        )
    ]
    _, fp_b = report.build_request(swapped, period_label="本周")
    assert fp_a != fp_b
    assert values_a["sources"] != ""


# ---------- 解析与校验 ----------


def test_parse_accepts_well_formed_report():
    parsed = report.parse_report(_valid(), sources=_page(1, 2))
    assert parsed.overview.startswith("这两周")
    assert parsed.topics[0].source_ids == [1, 2]
    assert parsed.reading_order[0].source_id == 1


def test_parse_strips_code_fence():
    wrapped = "```json\n" + _valid() + "\n```"
    parsed = report.parse_report(wrapped, sources=_page(1, 2))
    assert parsed.topics


def test_parse_rejects_broken_json():
    with pytest.raises(report.ReportError):
        report.parse_report("{不是 json", sources=_page(1))


def test_parse_rejects_non_object():
    with pytest.raises(report.ReportError):
        report.parse_report("[]", sources=_page(1))


def test_parse_rejects_missing_overview():
    with pytest.raises(report.ReportError):
        report.parse_report(_valid(overview=""), sources=_page(1, 2))


def test_parse_rejects_empty_topics():
    with pytest.raises(report.ReportError):
        report.parse_report(_valid(topics=[]), sources=_page(1, 2))


def test_parse_rejects_unknown_source_id():
    bad = _valid(
        topics=[{"title": "t", "summary": "s", "source_ids": [9]}],
        reading_order=[],
    )
    with pytest.raises(report.ReportError):
        report.parse_report(bad, sources=_page(1, 2))


def test_parse_rejects_duplicate_source_id():
    bad = _valid(
        topics=[{"title": "t", "summary": "s", "source_ids": [1, 1]}],
        reading_order=[],
    )
    with pytest.raises(report.ReportError):
        report.parse_report(bad, sources=_page(1, 2))


def test_parse_rejects_non_integer_source_id():
    bad = _valid(
        topics=[{"title": "t", "summary": "s", "source_ids": ["1"]}],
        reading_order=[],
    )
    with pytest.raises(report.ReportError):
        report.parse_report(bad, sources=_page(1, 2))


def test_parse_rejects_bool_source_id():
    """JSON 的 true 在 Python 里也是 int，必须单独排除。"""
    bad = _valid(
        topics=[{"title": "t", "summary": "s", "source_ids": [True]}],
        reading_order=[],
    )
    with pytest.raises(report.ReportError):
        report.parse_report(bad, sources=_page(1, 2))


def test_parse_rejects_too_many_topics():
    topics = [
        {"title": f"t{i}", "summary": "s", "source_ids": [1]}
        for i in range(report.MAX_TOPICS + 1)
    ]
    with pytest.raises(report.ReportError):
        report.parse_report(_valid(topics=topics), sources=_page(1, 2))


def test_parse_rejects_too_long_reading_order():
    order = [
        {"source_id": 1, "reason": "r"} for _ in range(report.MAX_READING_ORDER + 1)
    ]
    with pytest.raises(report.ReportError):
        report.parse_report(_valid(reading_order=order), sources=_page(1, 2))


def test_parse_rejects_duplicate_reading_order():
    order = [{"source_id": 1, "reason": "a"}, {"source_id": 1, "reason": "b"}]
    with pytest.raises(report.ReportError):
        report.parse_report(_valid(reading_order=order), sources=_page(1, 2))


def test_parse_allows_empty_caveats_and_order():
    parsed = report.parse_report(
        _valid(caveats=[], reading_order=[]), sources=_page(1, 2)
    )
    assert parsed.caveats == []
    assert parsed.reading_order == []


def test_parse_rejects_oversized_payload():
    bloated = _valid(overview="长" * 200_000)
    with pytest.raises(report.ReportError):
        report.parse_report(bloated, sources=_page(1, 2))


# ---------- 序列化 ----------


def test_serialize_includes_source_table():
    sources = _page(1, 2)
    parsed = report.parse_report(_valid(), sources=sources)
    payload = json.loads(report.serialize(parsed, sources=sources))
    assert payload["overview"].startswith("这两周")
    assert [s["id"] for s in payload["sources"]] == [1, 2]
    assert payload["sources"][0]["title"] == "标题1"


def test_serialize_keeps_chinese_unescaped():
    sources = _page(1, 2)
    parsed = report.parse_report(_valid(), sources=sources)
    raw = report.serialize(parsed, sources=sources)
    assert "这两周" in raw


# ---------- 取文范围 ----------


async def test_read_article_ids_dedupes_repeats(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 3)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    now_iso = to_iso(clock.now())
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=now_iso)
    await mark_read(db, user_id=user_id, article_id=ids[1], now_iso=now_iso)
    await mark_read(db, user_id=user_id, article_id=ids[1], now_iso=now_iso)

    start = clock.now()
    end = clock.now() + timedelta(hours=1)
    picked = await report.read_article_ids(db, user_id=user_id, start=start, end=end)
    assert sorted(picked) == sorted(ids[:2])


async def test_read_article_ids_respects_window(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)

    later = clock.now()
    start = later.replace(year=later.year + 1)
    picked = await report.read_article_ids(db, user_id=user_id, start=start, end=later)
    assert picked == []
