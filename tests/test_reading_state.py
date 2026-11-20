from datetime import timedelta

import pytest

from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader import changes, state
from airss.reader.state import (
    mark_all_read,
    mark_read,
    recompute_unread,
    set_state,
    unread_total,
)
from airss.reader.subscriptions import get_subscription, subscribe

ISO = "2026-01-01T00:00:00.000000Z"


async def make_user(db, email="a@e.com") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), ISO),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db, clock, url="https://example.com/feed") -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=normalize_url(url),
        title="源",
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


async def unread_of(db, user_id: int, feed_id: int) -> int:
    sub = await get_subscription(db, user_id, feed_id)
    assert sub is not None
    return sub.unread_count


# ---------- 懒创建 ----------


async def test_missing_state_reads_as_unread(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 3)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    st = await state.get_state(db, user_id, ids[0])
    assert st.is_read is False
    assert st.is_favorite is False

    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM user_article_state WHERE user_id = ?", (user_id,)
    )
    assert row is not None and row["n"] == 0


async def test_new_articles_are_unread_for_all_subscribers(db, clock):
    """spec 5.5：新文章对全部订阅者呈现未读，且状态表不新增行。"""
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())

    await add_articles(db, clock, feed_id, 2)

    assert await unread_of(db, alice, feed_id) == 2
    assert await unread_of(db, bob, feed_id) == 2
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM user_article_state")
    assert row is not None and row["n"] == 0


# ---------- 计数维护 ----------


async def test_mark_read_decreases_unread(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)

    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    assert await unread_of(db, user_id, feed_id) == 2


async def test_mark_read_twice_only_decrements_once(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)

    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    assert await unread_of(db, user_id, feed_id) == 2


async def test_unmark_read_restores_count(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)

    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO, read=False)
    assert await unread_of(db, user_id, feed_id) == 2


async def test_unread_count_never_goes_negative(db, clock):
    """计数漂移时至少别显示负数。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 1)

    await db.execute("UPDATE subscriptions SET unread_count = 0")
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    assert await unread_of(db, user_id, feed_id) == 0


async def test_favorite_does_not_change_unread(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)

    await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_favorite=True)
    assert await unread_of(db, user_id, feed_id) == 2

    st = await state.get_state(db, user_id, ids[0])
    assert st.is_favorite and not st.is_read


async def test_hiding_an_unread_article_decrements_unread(db, clock):
    """隐藏等于「不想再看到它」，与 recompute_unread 的口径一致。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)

    delta = await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=True)
    assert delta == -1
    assert await unread_of(db, user_id, feed_id) == 2

    # 取消隐藏要还原，否则用户取消隐藏后角标永远少一个
    delta = await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=False)
    assert delta == 1
    assert await unread_of(db, user_id, feed_id) == 3


async def test_hiding_a_read_article_does_not_touch_unread(db, clock):
    """已读文章本来就不计未读，隐藏它不应再减一次。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)

    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)
    delta = await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=True)

    assert delta == 0
    assert await unread_of(db, user_id, feed_id) == 1


async def test_mark_all_read_ignores_already_hidden(db, clock):
    """隐藏文章不计未读，全读时不能再减一次。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)
    await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=True)

    changed = await mark_all_read(db, user_id=user_id, feed_ids=[feed_id], now_iso=ISO)

    assert changed == 2
    assert await unread_of(db, user_id, feed_id) == 0


async def test_state_is_isolated_between_users(db, clock):
    """spec 5.11：A 已读不影响 B。"""
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)

    await mark_read(db, user_id=alice, article_id=ids[0], now_iso=ISO)

    assert (await state.get_state(db, alice, ids[0])).is_read is True
    assert (await state.get_state(db, bob, ids[0])).is_read is False
    assert await unread_of(db, alice, feed_id) == 1
    assert await unread_of(db, bob, feed_id) == 2


async def test_unknown_field_is_rejected(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)

    with pytest.raises(ValueError, match="未知的状态字段"):
        await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_starred=True)


# ---------- 批量已读与重算 ----------


async def test_mark_all_read_clears_range(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 5)

    changed = await mark_all_read(db, user_id=user_id, feed_ids=[feed_id], now_iso=ISO)

    assert changed == 5
    assert await unread_of(db, user_id, feed_id) == 0
    assert await unread_total(db, user_id) == 0


async def test_mark_all_read_skips_already_read(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 4)
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)

    changed = await mark_all_read(db, user_id=user_id, feed_ids=[feed_id], now_iso=ISO)
    assert changed == 3
    assert await unread_of(db, user_id, feed_id) == 0


# ---------- 以某篇为界批量标读 ----------


async def anchor_of(db, article_id: int) -> tuple[str, int]:
    row = await db.fetch_one(
        "SELECT published_at FROM articles WHERE id = ?", (article_id,)
    )
    assert row is not None
    return str(row["published_at"]), article_id


async def test_mark_all_read_before_anchor_only_touches_older(db, clock):
    """「此条及以下全读」：锚点与更早的标读，更新的保持未读。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 5)
    # 给每篇不同的发布时间，顺序与 ids 一致（ids 递增 = 越来越新）
    for index, article_id in enumerate(ids):
        await db.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-03-{10 + index:02d}T00:00:00.000000Z", article_id),
        )

    anchor_at, anchor_id = await anchor_of(db, ids[2])
    changed = await mark_all_read(
        db,
        user_id=user_id,
        feed_ids=[feed_id],
        now_iso=ISO,
        bound=(anchor_at, anchor_id, "before"),
    )

    # 闭区间：ids[0..2] 共三篇
    assert changed == 3
    rows = await db.fetch_all(
        "SELECT article_id, is_read FROM user_article_state WHERE user_id = ? ORDER BY article_id",
        (user_id,),
    )
    read_ids = {int(row["article_id"]) for row in rows if row["is_read"]}
    assert read_ids == set(ids[:3])
    assert await unread_of(db, user_id, feed_id) == 2


async def test_mark_all_read_after_anchor_only_touches_newer(db, clock):
    """「此条及以上全读」：锚点与更新的标读。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 5)
    for index, article_id in enumerate(ids):
        await db.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-03-{10 + index:02d}T00:00:00.000000Z", article_id),
        )

    anchor_at, anchor_id = await anchor_of(db, ids[2])
    changed = await mark_all_read(
        db,
        user_id=user_id,
        feed_ids=[feed_id],
        now_iso=ISO,
        bound=(anchor_at, anchor_id, "after"),
    )

    assert changed == 3
    rows = await db.fetch_all(
        "SELECT article_id, is_read FROM user_article_state WHERE user_id = ? ORDER BY article_id",
        (user_id,),
    )
    read_ids = {int(row["article_id"]) for row in rows if row["is_read"]}
    assert read_ids == set(ids[2:])
    assert await unread_of(db, user_id, feed_id) == 2


async def test_mark_all_read_bound_skips_already_read(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 4)
    for index, article_id in enumerate(ids):
        await db.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-03-{10 + index:02d}T00:00:00.000000Z", article_id),
        )
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)

    anchor_at, anchor_id = await anchor_of(db, ids[1])
    changed = await mark_all_read(
        db,
        user_id=user_id,
        feed_ids=[feed_id],
        now_iso=ISO,
        bound=(anchor_at, anchor_id, "before"),
    )
    assert changed == 1
    assert await unread_of(db, user_id, feed_id) == 2


async def test_mark_all_read_bound_ignores_other_feeds(db, clock):
    user_id = await make_user(db)
    feed_a = await make_feed(db, clock, "https://example.com/a")
    feed_b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=feed_a, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=feed_b, now=clock.now())
    ids_a = await add_articles(db, clock, feed_a, 3)
    ids_b = await add_articles(db, clock, feed_b, 3)
    for feed_ids in (ids_a, ids_b):
        for index, article_id in enumerate(feed_ids):
            await db.execute(
                "UPDATE articles SET published_at = ? WHERE id = ?",
                (f"2026-03-{10 + index:02d}T00:00:00.000000Z", article_id),
            )

    anchor_at, anchor_id = await anchor_of(db, ids_a[1])
    changed = await mark_all_read(
        db,
        user_id=user_id,
        feed_ids=[feed_a],
        now_iso=ISO,
        bound=(anchor_at, anchor_id, "before"),
    )

    assert changed == 2
    assert await unread_of(db, user_id, feed_a) == 1
    assert await unread_of(db, user_id, feed_b) == 3


async def test_recompute_fixes_drift(db, clock):
    """spec 5.8：重算后计数与实际一致。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 5)
    await mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)

    # 人为制造漂移
    await db.execute("UPDATE subscriptions SET unread_count = 99")
    fixes = await recompute_unread(db, user_id)

    assert fixes == [(feed_id, 99, 4)]
    assert await unread_of(db, user_id, feed_id) == 4


async def test_recompute_treats_hidden_as_read(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)
    await set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=True)

    await recompute_unread(db, user_id)
    assert await unread_of(db, user_id, feed_id) == 2


# ---------- 变更计数 ----------


async def test_article_revision_bumps_on_insert(db, clock):
    before = await changes.article_revision(db)
    feed_id = await make_feed(db, clock)
    await add_articles(db, clock, feed_id, 1)
    assert await changes.article_revision(db) == before + 1


async def test_article_revision_does_not_bump_on_resave(db, clock):
    feed_id = await make_feed(db, clock)
    await add_articles(db, clock, feed_id, 1)
    revision = await changes.article_revision(db)

    feed = await get_feed(db, feed_id)
    assert feed is not None
    await save_entries(
        db, feed, [RawEntry(title="文章0", url=f"https://example.com/{feed_id}/0")], now=clock.now()
    )
    assert await changes.article_revision(db) == revision


async def test_subscribers_change_seq_bumps_on_new_articles(db, clock):
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    carol = await make_user(db, "carol@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())

    alice_before = await changes.user_change_seq(db, alice)
    bob_before = await changes.user_change_seq(db, bob)
    carol_before = await changes.user_change_seq(db, carol)

    await add_articles(db, clock, feed_id, 1)

    assert await changes.user_change_seq(db, alice) == alice_before + 1
    assert await changes.user_change_seq(db, bob) == bob_before + 1
    # 未订阅者不该被打扰：spec 5.10 的核心
    assert await changes.user_change_seq(db, carol) == carol_before


async def test_unread_count_rises_for_each_subscriber(db, clock):
    """spec 5.7：3 篇新文章 × 5 个订阅者 → 各自 +3。"""
    users = [await make_user(db, f"u{i}@e.com") for i in range(5)]
    feed_id = await make_feed(db, clock)
    for uid in users:
        await subscribe(db, user_id=uid, feed_id=feed_id, now=clock.now())

    clock.advance(hours=1)
    await add_articles(db, clock, feed_id, 3)

    for uid in users:
        assert await unread_of(db, uid, feed_id) == 3
