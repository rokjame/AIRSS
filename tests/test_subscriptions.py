import sqlite3

import pytest

from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader import subscriptions as subs
from airss.reader.subscriptions import (
    feeds_in_category,
    normalize_category,
    set_category,
    subscribe,
    unsubscribe,
)


async def make_user(db, email="a@e.com", role="member") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', ?, '2026-01-01T00:00:00.000000Z') RETURNING id",
        (email, email.lower(), role),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db, clock, url="https://example.com/feed", visibility="public", owner_id=None) -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=normalize_url(url),
        title="源 " + url,
        link=None,
        source_type="rss",
        source_config={},
        visibility=visibility,
        owner_id=owner_id,
        now=clock.now(),
    )
    return feed.id


# ---------- 分类规范化 ----------


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, ""),
        ("", ""),
        ("  ", ""),
        ("技术", "技术"),
        (" 技术 / Python ", "技术/Python"),
        ("技术//Python", "技术/Python"),
        ("/技术/", "技术"),
        ("技术/Python/Web", "技术/Python/Web"),
    ],
)
def test_normalize_category(raw, expected):
    assert normalize_category(raw) == expected


def test_overlong_category_is_rejected():
    with pytest.raises(ValueError):
        normalize_category("x" * 300)


# ---------- 订阅 ----------


async def test_subscribe_records_category_and_position(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)

    sub = await subscribe(db, user_id=user_id, feed_id=feed_id, category="技术/Python", now=clock.now())

    assert sub.category == "技术/Python"
    assert sub.position == 0
    assert sub.unread_count == 0


async def test_subscribe_is_idempotent(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)

    first = await subscribe(db, user_id=user_id, feed_id=feed_id, category="技术", now=clock.now())
    clock.advance(minutes=1)
    second = await subscribe(db, user_id=user_id, feed_id=feed_id, category="别的", now=clock.now())

    assert first.category == second.category == "技术"
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM subscriptions")
    assert row is not None and row["n"] == 1


async def test_subscribe_counts_existing_articles(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    feed = await get_feed(db, feed_id)
    assert feed is not None
    await save_entries(
        db,
        feed,
        [RawEntry(title=f"文章{i}", url=f"https://example.com/{i}") for i in range(4)],
        now=clock.now(),
    )

    sub = await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    assert sub.unread_count == 4


async def test_positions_are_sequential(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")

    first = await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    second = await subscribe(db, user_id=user_id, feed_id=b, now=clock.now())

    assert (first.position, second.position) == (0, 1)


async def test_two_users_keep_separate_categories(db, clock):
    """spec 5.2：同一源被两个人订阅，分类互不影响。"""
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    feed_id = await make_feed(db, clock)

    await subscribe(db, user_id=alice, feed_id=feed_id, category="技术", now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, category="随便看看", now=clock.now())
    await set_category(db, user_id=bob, feed_id=feed_id, category="闲聊")

    alice_sub = await subs.get_subscription(db, alice, feed_id)
    bob_sub = await subs.get_subscription(db, bob, feed_id)
    assert alice_sub is not None and alice_sub.category == "技术"
    assert bob_sub is not None and bob_sub.category == "闲聊"


async def test_unsubscribe_only_affects_self(db, clock):
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())

    assert await unsubscribe(db, user_id=alice, feed_id=feed_id) is True
    assert await subs.get_subscription(db, alice, feed_id) is None
    assert await subs.get_subscription(db, bob, feed_id) is not None


async def test_unsubscribe_missing_returns_false(db, clock):
    user_id = await make_user(db)
    assert await unsubscribe(db, user_id=user_id, feed_id=999999) is False


async def test_subscribing_missing_feed_fails(db, clock):
    user_id = await make_user(db)
    with pytest.raises(sqlite3.IntegrityError):
        await subscribe(db, user_id=user_id, feed_id=999999, now=clock.now())


# ---------- 分类前缀匹配 ----------


async def test_prefix_does_not_match_similar_name(db, clock):
    """spec 5.3 的硬要求：`技术` 不能匹配 `技术评论`。"""
    user_id = await make_user(db)
    tech = await make_feed(db, clock, "https://example.com/tech")
    review = await make_feed(db, clock, "https://example.com/review")
    await subscribe(db, user_id=user_id, feed_id=tech, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=review, category="技术评论", now=clock.now())

    assert await feeds_in_category(db, user_id, "技术") == [tech]


async def test_prefix_matches_subcategories(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术/Python", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术/Go", now=clock.now())

    assert sorted(await feeds_in_category(db, user_id, "技术")) == sorted([a, b])


async def test_empty_category_only_matches_uncategorized(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术", now=clock.now())

    assert await feeds_in_category(db, user_id, "") == [a]


async def test_list_categories_excludes_empty(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术", now=clock.now())

    assert await subs.list_categories(db, user_id) == ["技术"]


async def test_custom_title_override(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    await subs.set_custom_title(db, user_id=user_id, feed_id=feed_id, custom_title="我的名字")
    sub = await subs.get_subscription(db, user_id, feed_id)
    assert sub is not None and sub.custom_title == "我的名字"

    # 空字符串等于清除
    await subs.set_custom_title(db, user_id=user_id, feed_id=feed_id, custom_title="  ")
    sub = await subs.get_subscription(db, user_id, feed_id)
    assert sub is not None and sub.custom_title is None


# ---------- 分类改名 / 删除 ----------


async def test_rename_category_renames_children_too(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术/Python", now=clock.now())

    affected = await subs.rename_category(db, user_id=user_id, path="技术", new_name="科技")

    assert affected == 2
    assert await subs.list_categories(db, user_id) == ["科技", "科技/Python"]


async def test_rename_category_only_changes_last_segment(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术/AI", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术/AI/大模型", now=clock.now())

    await subs.rename_category(db, user_id=user_id, path="技术/AI", new_name="机器学习")

    assert await subs.list_categories(db, user_id) == ["技术/机器学习", "技术/机器学习/大模型"]


async def test_rename_category_does_not_touch_similar_prefix(db, clock):
    """「技术」改名不能顺手把「技术评论」也改掉——这是前后缀匹配最容易翻车的地方。"""
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术评论", now=clock.now())

    await subs.rename_category(db, user_id=user_id, path="技术", new_name="科技")

    assert await subs.list_categories(db, user_id) == ["技术评论", "科技"]


async def test_rename_category_rejects_bad_input(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, category="技术", now=clock.now())

    with pytest.raises(ValueError):
        await subs.rename_category(db, user_id=user_id, path="", new_name="科技")
    with pytest.raises(ValueError):
        await subs.rename_category(db, user_id=user_id, path="技术", new_name="  ")
    with pytest.raises(ValueError):
        await subs.rename_category(db, user_id=user_id, path="技术", new_name="科技/AI")


async def test_rename_unknown_category_reports_zero(db, clock):
    user_id = await make_user(db)
    assert await subs.rename_category(db, user_id=user_id, path="不存在", new_name="新名") == 0


async def test_rename_category_is_per_user(db, clock):
    mine = await make_user(db)
    other = await make_user(db, email="b@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=mine, feed_id=feed_id, category="技术", now=clock.now())
    await subscribe(db, user_id=other, feed_id=feed_id, category="技术", now=clock.now())

    await subs.rename_category(db, user_id=mine, path="技术", new_name="科技")

    assert await subs.list_categories(db, mine) == ["科技"]
    assert await subs.list_categories(db, other) == ["技术"]


async def test_delete_category_moves_feeds_to_parent(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术/Python", now=clock.now())

    affected = await subs.delete_category(db, user_id=user_id, path="技术")

    assert affected == 2
    # 直接挂着的源回到根，子分类整体上提一级
    assert await subs.list_categories(db, user_id) == ["Python"]
    subs_a = await subs.get_subscription(db, user_id, a)
    assert subs_a is not None and subs_a.category == ""


async def test_delete_category_keeps_subscriptions(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, category="新闻", now=clock.now())

    await subs.delete_category(db, user_id=user_id, path="新闻")

    # 分类没了，订阅还在
    assert await subs.get_subscription(db, user_id, feed_id) is not None


async def test_delete_root_category_is_rejected(db, clock):
    user_id = await make_user(db)
    with pytest.raises(ValueError):
        await subs.delete_category(db, user_id=user_id, path="")


async def test_delete_unknown_category_reports_zero(db, clock):
    user_id = await make_user(db)
    assert await subs.delete_category(db, user_id=user_id, path="不存在") == 0


# ---------- 拖拽排序：一次性提交整份布局 ----------


async def test_apply_layout_rewrites_category_and_position(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="技术", now=clock.now())

    updated = await subs.apply_layout(
        db,
        user_id=user_id,
        items=[(b, "读书", 0), (a, "技术/AI", 1)],
    )

    assert updated == 2
    rows = {
        row["feed_id"]: (row["category"], row["position"])
        for row in await db.fetch_all(
            "SELECT feed_id, category, position FROM subscriptions WHERE user_id = ?",
            (user_id,),
        )
    }
    assert rows[b] == ("读书", 0)
    assert rows[a] == ("技术/AI", 1)


async def test_apply_layout_rejects_unowned_feed(db, clock):
    user_id = await make_user(db)
    other_id = await make_user(db, "b@e.com")
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await subscribe(db, user_id=other_id, feed_id=b, now=clock.now())

    with pytest.raises(ValueError):
        await subs.apply_layout(db, user_id=user_id, items=[(b, "技术", 0)])

    # 整批拒绝：合法的 a 也不能被写进去
    sub = await subs.get_subscription(db, user_id, a)
    assert sub is not None and sub.category == ""


async def test_apply_layout_rejects_too_deep_category(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())

    with pytest.raises(ValueError):
        await subs.apply_layout(db, user_id=user_id, items=[(a, "一/二/三/四/五/六", 0)])


async def test_apply_layout_is_per_user(db, clock):
    user_id = await make_user(db)
    other_id = await make_user(db, "b@e.com")
    a = await make_feed(db, clock, "https://example.com/a")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术", now=clock.now())
    await subscribe(db, user_id=other_id, feed_id=a, category="读书", now=clock.now())

    await subs.apply_layout(db, user_id=user_id, items=[(a, "新闻", 3)])

    mine = await subs.get_subscription(db, user_id, a)
    theirs = await subs.get_subscription(db, other_id, a)
    assert mine is not None and mine.category == "新闻"
    assert theirs is not None and theirs.category == "读书"


async def test_apply_layout_accepts_empty_list(db, clock):
    user_id = await make_user(db)
    assert await subs.apply_layout(db, user_id=user_id, items=[]) == 0


# ---------- 打开方式 ----------


async def test_view_mode_defaults_to_follow_global(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    sub = await subs.get_subscription(db, user_id, feed_id)
    assert sub is not None and sub.view_mode == subs.VIEW_MODE_GLOBAL


async def test_view_mode_round_trips(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    assert (
        await subs.set_view_mode(
            db, user_id=user_id, feed_id=feed_id, view_mode=subs.VIEW_MODE_WEBPAGE
        )
        is True
    )
    sub = await subs.get_subscription(db, user_id, feed_id)
    assert sub is not None and sub.view_mode == subs.VIEW_MODE_WEBPAGE

    # 空串恢复跟随全局
    await subs.set_view_mode(db, user_id=user_id, feed_id=feed_id, view_mode="")
    sub = await subs.get_subscription(db, user_id, feed_id)
    assert sub is not None and sub.view_mode == subs.VIEW_MODE_GLOBAL


async def test_view_mode_rejects_unknown_value(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())

    with pytest.raises(ValueError):
        await subs.set_view_mode(db, user_id=user_id, feed_id=feed_id, view_mode="iframe")


async def test_view_mode_missing_subscription_returns_false(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)

    assert (
        await subs.set_view_mode(
            db, user_id=user_id, feed_id=feed_id, view_mode=subs.VIEW_MODE_RENDERED
        )
        is False
    )


async def test_view_mode_is_per_user(db, clock):
    alice = await make_user(db, email="alice@e.com")
    bob = await make_user(db, email="bob@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())

    await subs.set_view_mode(
        db, user_id=alice, feed_id=feed_id, view_mode=subs.VIEW_MODE_WEBPAGE
    )

    alice_sub = await subs.get_subscription(db, alice, feed_id)
    bob_sub = await subs.get_subscription(db, bob, feed_id)
    assert alice_sub is not None and alice_sub.view_mode == subs.VIEW_MODE_WEBPAGE
    assert bob_sub is not None and bob_sub.view_mode == subs.VIEW_MODE_GLOBAL
