"""过滤规则：求值语义、入库自动应用、未读数联动。"""

from __future__ import annotations

import pytest

from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader import rules
from airss.reader.rules import RuleError
from airss.reader.subscriptions import get_subscription, subscribe

ISO = "2026-01-01T00:00:00.000000Z"


async def make_user(db, email="rules@e.com") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), ISO),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db, clock, *, title="源", url="https://example.com/feed") -> int:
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


async def add_articles(db, clock, feed_id: int, entries: list[RawEntry]) -> list[int]:
    feed = await get_feed(db, feed_id)
    assert feed is not None
    result = await save_entries(db, feed, entries, now=clock.now())
    return result.new_article_ids


async def unread_of(db, user_id: int, feed_id: int) -> int:
    sub = await get_subscription(db, user_id, feed_id)
    assert sub is not None
    return sub.unread_count


async def state_of(db, user_id: int, article_id: int) -> dict[str, bool]:
    row = await db.fetch_one(
        "SELECT is_read, is_favorite, is_hidden, is_read_later FROM user_article_state "
        "WHERE user_id = ? AND article_id = ?",
        (user_id, article_id),
    )
    if row is None:
        return {
            "is_read": False,
            "is_favorite": False,
            "is_hidden": False,
            "is_read_later": False,
        }
    return {
        "is_read": bool(row["is_read"]),
        "is_favorite": bool(row["is_favorite"]),
        "is_hidden": bool(row["is_hidden"]),
        "is_read_later": bool(row["is_read_later"]),
    }


# ---------- 条件校验 ----------


def test_text_condition_defaults_to_contains():
    conditions = rules.normalize_conditions(
        [{"field": "article_title", "values": ["Python"]}]
    )
    assert conditions == [
        {
            "field": "article_title",
            "operator": "contains",
            "logic": "and",
            "negate": False,
            "values": ["Python"],
        }
    ]


def test_value_and_values_are_merged():
    conditions = rules.normalize_conditions(
        [{"field": "author", "value": "A", "values": ["B", ""]}]
    )
    assert conditions[0]["values"] == ["A", "B"]


def test_unknown_field_rejected():
    with pytest.raises(RuleError, match="不支持"):
        rules.normalize_conditions([{"field": "nope", "values": ["x"]}])


def test_bad_regex_rejected_at_save_time():
    with pytest.raises(RuleError, match="正则不合法"):
        rules.normalize_conditions(
            [{"field": "article_title", "operator": "regex", "values": ["(["]}]
        )


def test_date_field_only_accepts_before_after():
    with pytest.raises(RuleError, match="日期条件"):
        rules.normalize_conditions(
            [{"field": "published_at", "operator": "contains", "values": ["2026"]}]
        )


def test_bool_field_forces_exact_and_defaults_true():
    conditions = rules.normalize_conditions([{"field": "is_read"}])
    assert conditions[0]["operator"] == "exact"
    assert conditions[0]["values"] == ["true"]


def test_unknown_action_rejected():
    with pytest.raises(RuleError, match="不支持的动作"):
        rules.normalize_actions(["explode"])


def test_empty_actions_rejected():
    with pytest.raises(RuleError, match="非空"):
        rules.normalize_actions([])


def test_duplicate_actions_collapsed():
    assert rules.normalize_actions(["favorite", "favorite", "hide"]) == [
        "favorite",
        "hide",
    ]


# ---------- 求值 ----------


def _ctx(**overrides):
    base = {
        "feed_name": "少数派",
        "feed_category": "科技",
        "article_title": "用 Python 写一个 RSS 阅读器",
        "article_summary": "介绍如何用 Python 实现",
        "article_content": "",
        "article_tags": ["python", "rss"],
        "author": "张三",
        "url": "https://sspai.com/post/1",
        "published_at": "2026-01-15T08:00:00Z",
        "is_read": False,
        "is_favorite": False,
        "is_hidden": False,
        "is_read_later": False,
    }
    base.update(overrides)
    return base


def test_empty_conditions_match_everything():
    assert rules.matches([], _ctx()) is True


def test_contains_is_case_insensitive():
    conditions = rules.normalize_conditions(
        [{"field": "article_title", "values": ["python"]}]
    )
    assert rules.matches(conditions, _ctx()) is True


def test_exact_requires_full_equality():
    conditions = rules.normalize_conditions(
        [{"field": "author", "operator": "exact", "values": ["张三"]}]
    )
    assert rules.matches(conditions, _ctx()) is True
    conditions = rules.normalize_conditions(
        [{"field": "author", "operator": "exact", "values": ["张"]}]
    )
    assert rules.matches(conditions, _ctx()) is False


def test_regex_matches():
    conditions = rules.normalize_conditions(
        [{"field": "url", "operator": "regex", "values": [r"/post/\d+$"]}]
    )
    assert rules.matches(conditions, _ctx()) is True


def test_negate_inverts():
    conditions = rules.normalize_conditions(
        [{"field": "article_title", "values": ["Rust"], "negate": True}]
    )
    assert rules.matches(conditions, _ctx()) is True


def test_any_value_matches():
    conditions = rules.normalize_conditions(
        [{"field": "article_title", "values": ["Rust", "Golang", "Python"]}]
    )
    assert rules.matches(conditions, _ctx()) is True


def test_tags_are_searched_as_list():
    conditions = rules.normalize_conditions(
        [{"field": "article_tags", "values": ["rss"]}]
    )
    assert rules.matches(conditions, _ctx()) is True


def test_and_binds_tighter_than_or():
    # A 真 and B 假 or C 真 → (A and B) or C = 真
    conditions = rules.normalize_conditions(
        [
            {"field": "article_title", "values": ["Python"], "logic": "and"},
            {"field": "author", "values": ["李四"], "logic": "and"},
            {"field": "feed_name", "values": ["少数派"], "logic": "or"},
        ]
    )
    assert rules.matches(conditions, _ctx()) is True

    # A 假 and B 真 or C 假 → 假
    conditions = rules.normalize_conditions(
        [
            {"field": "article_title", "values": ["Rust"], "logic": "and"},
            {"field": "author", "values": ["张三"], "logic": "and"},
            {"field": "feed_name", "values": ["知乎"], "logic": "or"},
        ]
    )
    assert rules.matches(conditions, _ctx()) is False


def test_bool_condition():
    conditions = rules.normalize_conditions([{"field": "is_favorite", "values": ["false"]}])
    assert rules.matches(conditions, _ctx()) is True
    conditions = rules.normalize_conditions([{"field": "is_favorite", "values": ["true"]}])
    assert rules.matches(conditions, _ctx(is_favorite=True)) is True


def test_date_condition():
    conditions = rules.normalize_conditions(
        [{"field": "published_at", "operator": "after", "values": ["2026-01-01"]}]
    )
    assert rules.matches(conditions, _ctx()) is True
    conditions = rules.normalize_conditions(
        [{"field": "published_at", "operator": "before", "values": ["2026-01-01"]}]
    )
    assert rules.matches(conditions, _ctx()) is False


def test_missing_published_at_fails_date_condition():
    conditions = rules.normalize_conditions(
        [{"field": "published_at", "operator": "after", "values": ["2026-01-01"]}]
    )
    assert rules.matches(conditions, _ctx(published_at=None)) is False


# ---------- 存表 ----------


async def test_create_list_update_delete(db, clock):
    user_id = await make_user(db)
    rule = await rules.create_rule(
        db,
        user_id=user_id,
        name="收藏 Python",
        conditions=[{"field": "article_title", "values": ["Python"]}],
        actions=["favorite"],
        now_iso=ISO,
    )
    assert rule.position == 0

    listed = await rules.list_rules(db, user_id)
    assert [item.id for item in listed] == [rule.id]

    updated = await rules.update_rule(
        db, user_id=user_id, rule_id=rule.id, now_iso=ISO, enabled=False, name="改名"
    )
    assert updated is not None
    assert updated.enabled is False
    assert updated.name == "改名"

    assert await rules.delete_rule(db, user_id=user_id, rule_id=rule.id) is True
    assert await rules.list_rules(db, user_id) == []


async def test_rules_are_scoped_to_user(db, clock):
    alice = await make_user(db, "a@e.com")
    bob = await make_user(db, "b@e.com")
    rule = await rules.create_rule(
        db,
        user_id=alice,
        name="x",
        conditions=[{"field": "author", "values": ["y"]}],
        actions=["favorite"],
        now_iso=ISO,
    )
    assert await rules.get_rule(db, user_id=bob, rule_id=rule.id) is None
    assert await rules.delete_rule(db, user_id=bob, rule_id=rule.id) is False


async def test_position_follows_creation_order(db, clock):
    user_id = await make_user(db)
    first = await rules.create_rule(
        db, user_id=user_id, name="1", conditions=[], actions=["favorite"], now_iso=ISO
    )
    second = await rules.create_rule(
        db, user_id=user_id, name="2", conditions=[], actions=["hide"], now_iso=ISO
    )
    assert (first.position, second.position) == (0, 1)

    await rules.reorder(db, user_id=user_id, rule_ids=[second.id, first.id], now_iso=ISO)
    listed = await rules.list_rules(db, user_id)
    assert [item.id for item in listed] == [second.id, first.id]


# ---------- 入库自动应用 ----------


async def test_new_article_is_automatically_favorited(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="收藏 Python",
        conditions=[{"field": "article_title", "values": ["Python"]}],
        actions=["favorite"],
        now_iso=ISO,
    )

    ids = await add_articles(
        db,
        clock,
        feed_id,
        [
            RawEntry(title="用 Python 写爬虫", url="https://e.com/1"),
            RawEntry(title="用 Rust 写爬虫", url="https://e.com/2"),
        ],
    )

    assert (await state_of(db, user_id, ids[0]))["is_favorite"] is True
    assert (await state_of(db, user_id, ids[1]))["is_favorite"] is False


async def test_mark_read_rule_lowers_unread_count(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="自动已读",
        conditions=[{"field": "feed_name", "values": ["源"]}],
        actions=["mark_read"],
        now_iso=ISO,
    )

    await add_articles(
        db, clock, feed_id, [RawEntry(title=f"文章{i}", url=f"https://e.com/{i}") for i in range(3)]
    )

    # 3 篇都命中规则 → 全部标读 → 未读数应为 0，而不是 3
    assert await unread_of(db, user_id, feed_id) == 0


async def test_hide_rule_also_lowers_unread_count(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="隐藏广告",
        conditions=[{"field": "article_title", "values": ["广告"]}],
        actions=["hide"],
        now_iso=ISO,
    )

    ids = await add_articles(
        db,
        clock,
        feed_id,
        [
            RawEntry(title="这是一条广告", url="https://e.com/ad"),
            RawEntry(title="正常文章", url="https://e.com/ok"),
        ],
    )

    assert (await state_of(db, user_id, ids[0]))["is_hidden"] is True
    # 未读口径是"既没读也没隐藏"，所以隐藏后未读数应从 2 降到 1
    assert await unread_of(db, user_id, feed_id) == 1


async def test_first_matching_rule_wins(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="先收藏",
        conditions=[{"field": "article_title", "values": ["Python"]}],
        actions=["favorite"],
        now_iso=ISO,
    )
    await rules.create_rule(
        db,
        user_id=user_id,
        name="后隐藏",
        conditions=[{"field": "article_title", "values": ["Python"]}],
        actions=["hide"],
        now_iso=ISO,
    )

    ids = await add_articles(
        db, clock, feed_id, [RawEntry(title="Python 教程", url="https://e.com/p")]
    )

    state = await state_of(db, user_id, ids[0])
    assert state["is_favorite"] is True
    assert state["is_hidden"] is False


async def test_disabled_rule_is_skipped(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="关掉的规则",
        conditions=[],
        actions=["favorite"],
        enabled=False,
        now_iso=ISO,
    )

    ids = await add_articles(
        db, clock, feed_id, [RawEntry(title="任意", url="https://e.com/x")]
    )
    assert (await state_of(db, user_id, ids[0]))["is_favorite"] is False


async def test_rule_only_affects_its_owner(db, clock):
    alice = await make_user(db, "a@e.com")
    bob = await make_user(db, "b@e.com")
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=alice,
        name="alice 的规则",
        conditions=[],
        actions=["mark_read"],
        now_iso=ISO,
    )

    ids = await add_articles(
        db, clock, feed_id, [RawEntry(title="共享文章", url="https://e.com/s")]
    )

    assert (await state_of(db, alice, ids[0]))["is_read"] is True
    assert (await state_of(db, bob, ids[0]))["is_read"] is False
    assert await unread_of(db, bob, feed_id) == 1


async def test_content_condition_uses_stored_full_text(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await rules.create_rule(
        db,
        user_id=user_id,
        name="正文含关键词",
        conditions=[
            {"field": "article_content", "values": ["量子计算"]},
        ],
        actions=["read_later"],
        now_iso=ISO,
    )

    ids = await add_articles(
        db,
        clock,
        feed_id,
        [
            RawEntry(
                title="A",
                url="https://e.com/a",
                content_html="<p>" + "量子计算" + "很长的正文" * 100 + "</p>",
            ),
            RawEntry(
                title="B",
                url="https://e.com/b",
                content_html="<p>" + "无关内容" * 100 + "</p>",
            ),
        ],
    )

    assert (await state_of(db, user_id, ids[0]))["is_read_later"] is True
    assert (await state_of(db, user_id, ids[1]))["is_read_later"] is False


async def test_apply_to_history(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(
        db, clock, feed_id, [RawEntry(title="历史文章", url="https://e.com/h")]
    )
    assert (await state_of(db, user_id, ids[0]))["is_favorite"] is False

    rule = await rules.create_rule(
        db,
        user_id=user_id,
        name="补收藏",
        conditions=[{"field": "article_title", "values": ["历史"]}],
        actions=["favorite"],
        now_iso=ISO,
    )
    applied = await rules.apply_rule_to_history(
        db, user_id=user_id, rule=rule, now_iso=ISO
    )
    assert applied == 1
    assert (await state_of(db, user_id, ids[0]))["is_favorite"] is True


async def test_apply_to_history_does_not_double_count_unread(db, clock):
    """补应用把未读标成已读后，未读数要和 recompute 的结果一致。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(
        db, clock, feed_id, [RawEntry(title=f"文{i}", url=f"https://e.com/{i}") for i in range(4)]
    )
    assert await unread_of(db, user_id, feed_id) == 4

    rule = await rules.create_rule(
        db, user_id=user_id, name="全部已读", conditions=[], actions=["mark_read"], now_iso=ISO
    )
    await rules.apply_rule_to_history(db, user_id=user_id, rule=rule, now_iso=ISO)
    assert await unread_of(db, user_id, feed_id) == 0
