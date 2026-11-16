"""应用内通知的存储层与触发规则。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from airss.feed import refresh as feed_refresh
from airss.feed import store as feed_store
from airss.reader import activity
from airss.store.clock import FrozenClock, to_iso
from airss.store.db import Database

NOW = datetime(2026, 3, 11, 9, 0, tzinfo=timezone.utc)


async def make_user(db: Database, email: str) -> int:
    row = await db.fetch_one(
        """
        INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at)
        VALUES (?, ?, ?, 'x', 'member', ?) RETURNING id
        """,
        (email, email.lower(), email.split("@")[0], to_iso(NOW)),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db: Database, url: str, *, title: str = "测试源") -> int:
    row = await db.fetch_one(
        """
        INSERT INTO feeds (url_normalized, url, title, created_at, next_refresh_at)
        VALUES (?, ?, ?, ?, ?) RETURNING id
        """,
        (url, url, title, to_iso(NOW), to_iso(NOW)),
    )
    assert row is not None
    return int(row["id"])


async def subscribe(db: Database, user_id: int, feed_id: int) -> None:
    await db.execute(
        "INSERT INTO subscriptions (user_id, feed_id, created_at) VALUES (?, ?, ?)",
        (user_id, feed_id, to_iso(NOW)),
    )


async def test_record_and_list_round_trip(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db,
        user_ids=[uid],
        kind=activity.KIND_FEED_FAILURE,
        level=activity.LEVEL_WARNING,
        title="源挂了",
        detail="连接超时",
        link="/subscriptions",
        now=NOW,
    )
    entries, cursor = await activity.list_entries(db, user_id=uid)
    assert cursor is None
    assert len(entries) == 1
    entry = entries[0]
    assert entry.kind == activity.KIND_FEED_FAILURE
    assert entry.level == activity.LEVEL_WARNING
    assert entry.detail == "连接超时"
    assert entry.link == "/subscriptions"
    assert entry.read is False


async def test_record_is_per_user(db: Database) -> None:
    alice = await make_user(db, "alice@example.com")
    bob = await make_user(db, "bob@example.com")
    await activity.record(
        db,
        user_ids=[alice],
        kind=activity.KIND_FEED_FAILURE,
        level=activity.LEVEL_ERROR,
        title="只有 alice 能看到",
        now=NOW,
    )
    assert len((await activity.list_entries(db, user_id=alice))[0]) == 1
    assert (await activity.list_entries(db, user_id=bob))[0] == []


async def test_record_rejects_unknown_level(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    written = await activity.record(
        db, user_ids=[uid], kind="x", level="catastrophe", title="不该写进去", now=NOW
    )
    assert written == 0
    assert (await activity.list_entries(db, user_id=uid))[0] == []


async def test_record_deduplicates_user_ids(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    written = await activity.record(
        db,
        user_ids=[uid, uid, uid],
        kind="x",
        level=activity.LEVEL_INFO,
        title="一条",
        now=NOW,
    )
    assert written == 1


async def test_coalesce_skips_when_unread_exists(db: Database) -> None:
    """同一 kind 已有未读时不再追加：每小时一次的清理不该刷屏。"""
    uid = await make_user(db, "a@example.com")
    first = await activity.record(
        db,
        user_ids=[uid],
        kind=activity.KIND_CLEANUP,
        level=activity.LEVEL_INFO,
        title="清理完成",
        now=NOW,
        coalesce=True,
    )
    second = await activity.record(
        db,
        user_ids=[uid],
        kind=activity.KIND_CLEANUP,
        level=activity.LEVEL_INFO,
        title="清理完成",
        now=NOW + timedelta(hours=1),
        coalesce=True,
    )
    assert first == 1
    assert second == 0


async def test_coalesce_allows_new_entry_after_read(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db,
        user_ids=[uid],
        kind=activity.KIND_CLEANUP,
        level=activity.LEVEL_INFO,
        title="第一次",
        now=NOW,
        coalesce=True,
    )
    await activity.mark_read(db, user_id=uid, ids=None, now=NOW)
    written = await activity.record(
        db,
        user_ids=[uid],
        kind=activity.KIND_CLEANUP,
        level=activity.LEVEL_INFO,
        title="第二次",
        now=NOW + timedelta(hours=1),
        coalesce=True,
    )
    assert written == 1


async def test_list_is_newest_first(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    for index in range(3):
        await activity.record(
            db,
            user_ids=[uid],
            kind="x",
            level=activity.LEVEL_INFO,
            title=f"第 {index} 条",
            now=NOW + timedelta(minutes=index),
        )
    entries, _ = await activity.list_entries(db, user_id=uid)
    assert [entry.title for entry in entries] == ["第 2 条", "第 1 条", "第 0 条"]


async def test_pagination_uses_id_cursor(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    for index in range(5):
        await activity.record(
            db,
            user_ids=[uid],
            kind="x",
            level=activity.LEVEL_INFO,
            title=f"第 {index} 条",
            now=NOW,
        )
    page1, cursor = await activity.list_entries(db, user_id=uid, limit=2)
    assert [entry.title for entry in page1] == ["第 4 条", "第 3 条"]
    assert cursor is not None
    page2, cursor2 = await activity.list_entries(db, user_id=uid, limit=2, cursor=cursor)
    assert [entry.title for entry in page2] == ["第 2 条", "第 1 条"]
    page3, cursor3 = await activity.list_entries(db, user_id=uid, limit=2, cursor=cursor2)
    assert [entry.title for entry in page3] == ["第 0 条"]
    assert cursor3 is None


async def test_unread_only_filter(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db, user_ids=[uid], kind="a", level=activity.LEVEL_INFO, title="已读的", now=NOW
    )
    await activity.record(
        db, user_ids=[uid], kind="b", level=activity.LEVEL_INFO, title="未读的", now=NOW
    )
    entries, _ = await activity.list_entries(db, user_id=uid)
    await activity.mark_read(db, user_id=uid, ids=[entries[1].id], now=NOW)
    unread, _ = await activity.list_entries(db, user_id=uid, unread_only=True)
    assert [entry.title for entry in unread] == ["未读的"]


async def test_mark_read_by_ids_only_touches_own(db: Database) -> None:
    alice = await make_user(db, "alice@example.com")
    bob = await make_user(db, "bob@example.com")
    await activity.record(
        db, user_ids=[alice, bob], kind="x", level=activity.LEVEL_INFO, title="共同的事件", now=NOW
    )
    alice_entries, _ = await activity.list_entries(db, user_id=alice)
    updated = await activity.mark_read(db, user_id=alice, ids=[alice_entries[0].id], now=NOW)
    assert updated == 1
    bob_entries, _ = await activity.list_entries(db, user_id=bob)
    assert bob_entries[0].read is False


async def test_mark_read_all(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    for _ in range(3):
        await activity.record(
            db, user_ids=[uid], kind="x", level=activity.LEVEL_INFO, title="x", now=NOW
        )
    assert await activity.unread_count(db, user_id=uid) == 3
    updated = await activity.mark_read(db, user_id=uid, ids=None, now=NOW)
    assert updated == 3
    assert await activity.unread_count(db, user_id=uid) == 0


async def test_clear_removes_everything(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db, user_ids=[uid], kind="x", level=activity.LEVEL_INFO, title="x", now=NOW
    )
    assert await activity.clear(db, user_id=uid) == 1
    assert (await activity.list_entries(db, user_id=uid))[0] == []


async def test_retention_drops_oldest(db: Database, monkeypatch) -> None:
    monkeypatch.setattr(activity, "MAX_KEEP_PER_USER", 5)
    uid = await make_user(db, "a@example.com")
    for index in range(8):
        await activity.record(
            db,
            user_ids=[uid],
            kind="x",
            level=activity.LEVEL_INFO,
            title=f"第 {index} 条",
            now=NOW,
        )
    entries, _ = await activity.list_entries(db, user_id=uid, limit=100)
    assert len(entries) == 5
    assert entries[0].title == "第 7 条"
    assert entries[-1].title == "第 3 条"


async def test_title_and_detail_are_clipped(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db,
        user_ids=[uid],
        kind="x",
        level=activity.LEVEL_INFO,
        title="标" * 500,
        detail="细" * 5000,
        now=NOW,
    )
    entry = (await activity.list_entries(db, user_id=uid))[0][0]
    assert len(entry.title) == activity.TITLE_LIMIT
    assert entry.title.endswith("…")
    assert len(entry.detail) == activity.DETAIL_LIMIT


async def test_deleting_user_cascades(db: Database) -> None:
    uid = await make_user(db, "a@example.com")
    await activity.record(
        db, user_ids=[uid], kind="x", level=activity.LEVEL_INFO, title="x", now=NOW
    )
    with db.transaction() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    assert (await activity.list_entries(db, user_id=uid))[0] == []


# ---------- 抓取失败与恢复的触发 ----------


async def test_failure_notifies_at_threshold(db: Database, monkeypatch) -> None:
    uid = await make_user(db, "a@example.com")
    feed_id = await make_feed(db, "https://example.com/feed.xml", title="示例源")
    await subscribe(db, uid, feed_id)

    monkeypatch.setattr(feed_refresh, "fetch", _boom)
    clock = FrozenClock(NOW)
    for attempt in range(activity.FAILURE_NOTIFY_AT - 1):
        await feed_refresh.refresh_feed(db, feed_id, now=clock)
    assert (await activity.list_entries(db, user_id=uid))[0] == []

    await feed_refresh.refresh_feed(db, feed_id, now=clock)
    entries, _ = await activity.list_entries(db, user_id=uid)
    assert len(entries) == 1
    assert entries[0].kind == activity.KIND_FEED_FAILURE
    assert entries[0].level == activity.LEVEL_WARNING
    assert "示例源" in entries[0].title


async def test_failure_does_not_repeat_after_threshold(db: Database, monkeypatch) -> None:
    uid = await make_user(db, "a@example.com")
    feed_id = await make_feed(db, "https://example.com/feed.xml")
    await subscribe(db, uid, feed_id)
    monkeypatch.setattr(feed_refresh, "fetch", _boom)
    clock = FrozenClock(NOW)
    for _ in range(activity.FAILURE_NOTIFY_AT + 3):
        await feed_refresh.refresh_feed(db, feed_id, now=clock)
    entries, _ = await activity.list_entries(db, user_id=uid)
    assert len(entries) == 1


async def test_notification_only_reaches_subscribers(db: Database, monkeypatch) -> None:
    alice = await make_user(db, "alice@example.com")
    bob = await make_user(db, "bob@example.com")
    feed_id = await make_feed(db, "https://example.com/feed.xml")
    await subscribe(db, alice, feed_id)
    monkeypatch.setattr(feed_refresh, "fetch", _boom)
    clock = FrozenClock(NOW)
    for _ in range(activity.FAILURE_NOTIFY_AT):
        await feed_refresh.refresh_feed(db, feed_id, now=clock)
    assert len((await activity.list_entries(db, user_id=alice))[0]) == 1
    assert (await activity.list_entries(db, user_id=bob))[0] == []


async def _boom(*args, **kwargs):
    raise RuntimeError("连接超时")


async def test_recovery_clears_failure_state_and_notifies(db: Database, monkeypatch) -> None:
    uid = await make_user(db, "a@example.com")
    feed_id = await make_feed(db, "https://example.com/feed.xml", title="示例源")
    await subscribe(db, uid, feed_id)

    clock = FrozenClock(NOW)
    monkeypatch.setattr(feed_refresh, "fetch", _boom)
    for _ in range(activity.FAILURE_NOTIFY_AT):
        await feed_refresh.refresh_feed(db, feed_id, now=clock)

    monkeypatch.setattr(feed_refresh, "fetch", _ok)
    await feed_refresh.refresh_feed(db, feed_id, now=clock)

    entries, _ = await activity.list_entries(db, user_id=uid)
    kinds = [entry.kind for entry in entries]
    assert activity.KIND_FEED_RECOVERED in kinds
    feed = await feed_store.get_feed(db, feed_id)
    assert feed is not None
    assert feed.failure_count == 0


async def _ok(*args, **kwargs):
    from airss.feed.fetch import FetchResult

    body = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>t</title><link>https://example.com</link>"
        "<item><guid>g1</guid><title>一条</title><link>https://example.com/1</link></item>"
        "</channel></rss>"
    ).encode("utf-8")
    return FetchResult(
        body=body,
        content_type="application/rss+xml",
        final_url="https://example.com/feed.xml",
        status=200,
        etag=None,
        last_modified=None,
    )
