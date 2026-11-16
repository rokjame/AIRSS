"""阅读统计的窗口计算与聚合口径。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader import stats
from airss.reader.state import mark_all_read, mark_read
from airss.reader.subscriptions import subscribe
from airss.store.clock import to_iso

ISO = "2026-01-01T00:00:00.000000Z"
# 2026-03-11 是周三，用来验证"周从周一算起"
WED = datetime(2026, 3, 11, 9, 0, tzinfo=timezone.utc)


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


async def record(db, user_id: int, article_ids: list[int], moment: datetime) -> None:
    await stats.record_reads(
        db, user_id=user_id, article_ids=article_ids, now_iso=to_iso(moment)
    )


# ---------- 窗口计算 ----------


def test_week_starts_on_monday():
    period = stats.resolve_period("week", now=WED)
    assert period.start is not None
    # 2026-03-11 是周三，本周一应为 2026-03-09
    assert period.start.isoformat().startswith("2026-03-09T00:00:00")
    assert period.label == "2026-03-09 ~ 2026-03-15"


def test_week_offset_moves_back_one_week():
    current = stats.resolve_period("week", now=WED)
    previous = stats.resolve_period("week", now=WED, offset=1)
    assert current.start is not None and previous.start is not None
    assert (current.start - previous.start).days == 7
    assert previous.has_next is True


def test_month_label_and_bounds():
    period = stats.resolve_period("month", now=WED)
    assert period.label == "2026 年 03 月"
    assert period.start is not None
    assert period.start.isoformat().startswith("2026-03-01T00:00:00")


def test_month_offset_crosses_year_boundary():
    period = stats.resolve_period(
        "month", now=datetime(2026, 2, 10, tzinfo=timezone.utc), offset=3
    )
    assert period.label == "2025 年 11 月"


def test_year_period_uses_month_buckets():
    period = stats.resolve_period("year", now=WED)
    assert period.label == "2026 年"
    assert period.bucket == "month"


def test_all_period_has_no_start_and_cannot_navigate():
    period = stats.resolve_period("all", now=WED)
    assert period.start is None
    assert period.can_navigate is False
    assert period.has_previous is False
    assert period.has_next is False


def test_timezone_shifts_day_boundary():
    """UTC 23:30 在东八区已经是第二天。"""
    late = datetime(2026, 3, 11, 23, 30, tzinfo=timezone.utc)
    period = stats.resolve_period("month", now=late, tz_minutes=480)
    # 本地 3 月 12 日 07:30，仍属三月；起点按本地 3 月 1 日 00:00 折算回 UTC
    assert period.start is not None
    assert period.start == datetime(2026, 2, 28, 16, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"period": "day"},
        {"period": "week", "offset": -1},
        {"period": "week", "tz_minutes": 1000},
    ],
)
def test_invalid_input_is_rejected(kwargs):
    with pytest.raises(stats.StatsError):
        stats.resolve_period(now=WED, **kwargs)


# ---------- 聚合 ----------


async def test_empty_history_reports_zeros(db, clock):
    user_id = await make_user(db)
    summary = await stats.summary(
        db, user_id=user_id, period="week", now=clock.now()
    )
    assert summary.reads == 0
    assert summary.articles == 0
    assert summary.series == []
    assert summary.by_feed == []
    assert summary.by_hour == [0] * 24


async def test_reads_are_counted_per_event_and_per_article(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 3)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    moment = clock.now()
    await record(db, user_id, [ids[0], ids[1]], moment)
    await record(db, user_id, [ids[1]], moment)

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.reads == 3
    # 一篇文章读两遍只算一篇
    assert summary.articles == 2
    assert summary.feeds == 1


async def test_mark_read_writes_an_event(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    now_iso = to_iso(clock.now())
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=now_iso)
    # 再点一次已读不该重复记事件
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=now_iso)

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.reads == 1
    assert summary.articles == 1


async def test_unread_is_not_recorded(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    now_iso = to_iso(clock.now())
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=now_iso)
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=now_iso, read=False)

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    # 取消已读不是一次阅读行为
    assert summary.reads == 1


async def test_mark_all_read_does_not_count_as_reading(db, clock):
    """一次清空收件箱不等于读了这些文章，否则统计会瞬间失真。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await add_articles(db, clock, feed_id, 20)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    await mark_all_read(
        db, user_id=user_id, feed_ids=[feed_id], now_iso=to_iso(clock.now())
    )

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.reads == 0


async def test_events_outside_window_are_excluded(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    # 2026-03-11 那一周里的周一 vs 上一周
    await record(db, user_id, [ids[0]], datetime(2026, 3, 9, 10, tzinfo=timezone.utc))
    await record(db, user_id, [ids[1]], datetime(2026, 3, 2, 10, tzinfo=timezone.utc))

    current = await stats.summary(db, user_id=user_id, period="week", now=WED)
    previous = await stats.summary(db, user_id=user_id, period="week", now=WED, offset=1)
    assert current.reads == 1
    assert previous.reads == 1


async def test_local_timezone_changes_the_day_bucket(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    # UTC 3 月 9 日 23:30 = 东八区 3 月 10 日 07:30
    await record(db, user_id, ids, datetime(2026, 3, 9, 23, 30, tzinfo=timezone.utc))

    utc = await stats.summary(db, user_id=user_id, period="week", now=WED, tz_minutes=0)
    east = await stats.summary(
        db, user_id=user_id, period="week", now=WED, tz_minutes=480
    )
    assert utc.series[0].bucket == "2026-03-09"
    assert east.series[0].bucket == "2026-03-10"


async def test_by_feed_prefers_custom_title(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock, title="原标题")
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await db.execute(
        "UPDATE subscriptions SET custom_title = ? WHERE user_id = ? AND feed_id = ?",
        ("我改的名字", user_id, feed_id),
    )

    await record(db, user_id, ids, clock.now())
    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.by_feed[0].feed_title == "我改的名字"
    assert summary.by_feed[0].reads == 2


async def test_by_hour_uses_local_hour(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    await record(db, user_id, ids, datetime(2026, 3, 9, 1, 0, tzinfo=timezone.utc))

    utc = await stats.summary(db, user_id=user_id, period="week", now=WED)
    east = await stats.summary(
        db, user_id=user_id, period="week", now=WED, tz_minutes=480
    )
    assert utc.by_hour[1] == 1
    assert east.by_hour[9] == 1


async def test_delete_article_removes_its_events(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await record(db, user_id, ids, clock.now())

    await db.execute("DELETE FROM articles WHERE id = ?", (ids[0],))

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.reads == 1
    assert summary.articles == 1


async def test_unread_backlog_reflects_subscriptions(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await add_articles(db, clock, feed_id, 4)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    summary = await stats.summary(db, user_id=user_id, period="week", now=clock.now())
    assert summary.unread_backlog == 4


async def test_all_period_aggregates_everything(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 2)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    await record(db, user_id, [ids[0]], datetime(2020, 1, 1, tzinfo=timezone.utc))
    await record(db, user_id, [ids[1]], datetime(2026, 3, 9, tzinfo=timezone.utc))

    summary = await stats.summary(db, user_id=user_id, period="all", now=WED)
    assert summary.reads == 2
