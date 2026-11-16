from datetime import datetime, timedelta, timezone

import pytest

from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url
from airss.reader import state
from airss.reader.articles import (
    MAX_PAGE_SIZE,
    Filter,
    Scope,
    article_for_user,
    clamp_page_size,
    list_articles,
)
from airss.reader.subscriptions import subscribe

ISO = "2026-01-01T00:00:00.000000Z"


async def make_user(db, email="a@e.com") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), ISO),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(
    db, clock, url="https://example.com/feed", visibility="public", owner_id=None
) -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=normalize_url(url),
        title="源",
        link=None,
        source_type="rss",
        source_config={},
        visibility=visibility,
        owner_id=owner_id,
        now=clock.now(),
    )
    return feed.id


async def add_articles(db, clock, feed_id: int, count: int, *, hours_apart: int = 1) -> list[int]:
    """按时间递增造文章，最旧的先入库。"""
    feed = await get_feed(db, feed_id)
    assert feed is not None
    ids: list[int] = []
    for i in range(count):
        moment = clock.now() + timedelta(hours=i * hours_apart)
        result = await save_entries(
            db,
            feed,
            [
                RawEntry(
                    title=f"文章{i}",
                    url=f"https://example.com/{feed_id}/{i}",
                    published_at=moment,
                )
            ],
            now=moment,
        )
        ids.extend(result.new_article_ids)
    return ids


async def test_empty_list(db, clock):
    user_id = await make_user(db)
    page = await list_articles(db, user_id=user_id)
    assert page.articles == []
    assert page.has_more is False
    assert page.next_cursor is None


async def test_orders_newest_first(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 3)

    page = await list_articles(db, user_id=user_id)
    assert [a.title for a in page.articles] == ["文章2", "文章1", "文章0"]


async def test_only_subscribed_feeds_appear(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await add_articles(db, clock, a, 2)
    await add_articles(db, clock, b, 2)

    page = await list_articles(db, user_id=user_id)
    assert {art.feed_id for art in page.articles} == {a}


async def test_scope_feed(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, now=clock.now())
    await add_articles(db, clock, a, 2)
    await add_articles(db, clock, b, 3)

    page = await list_articles(db, user_id=user_id, scope=Scope.FEED, feed_id=a)
    assert len(page.articles) == 2


async def test_scope_category_includes_subcategories(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, category="技术/Python", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, category="生活", now=clock.now())
    await add_articles(db, clock, a, 2)
    await add_articles(db, clock, b, 2)

    page = await list_articles(db, user_id=user_id, scope=Scope.CATEGORY, category="技术")
    assert {art.feed_id for art in page.articles} == {a}


async def test_empty_category_returns_nothing(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, category="技术", now=clock.now())
    await add_articles(db, clock, feed_id, 2)

    page = await list_articles(db, user_id=user_id, scope=Scope.CATEGORY, category="不存在")
    assert page.articles == []


async def test_unread_filter(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)
    await state.mark_read(db, user_id=user_id, article_id=ids[0], now_iso=ISO)

    page = await list_articles(db, user_id=user_id, filter_=Filter.UNREAD)
    assert len(page.articles) == 2
    assert all(not a.is_read for a in page.articles)


async def test_favorite_filter(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)
    await state.set_state(db, user_id=user_id, article_id=ids[1], now_iso=ISO, is_favorite=True)

    page = await list_articles(db, user_id=user_id, filter_=Filter.FAVORITE)
    assert [a.id for a in page.articles] == [ids[1]]


async def test_read_later_filter(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)
    await state.set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_read_later=True)

    page = await list_articles(db, user_id=user_id, filter_=Filter.READ_LATER)
    assert [a.id for a in page.articles] == [ids[0]]


async def test_hidden_articles_never_appear(db, clock):
    """spec 5.11：隐藏即移出列表，且不因过滤条件不同而漏出。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 3)
    await state.set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_hidden=True)

    all_page = await list_articles(db, user_id=user_id)
    unread_page = await list_articles(db, user_id=user_id, filter_=Filter.UNREAD)
    assert ids[0] not in {a.id for a in all_page.articles}
    assert ids[0] not in {a.id for a in unread_page.articles}


# ---------- 键集分页 ----------


async def test_pagination_covers_everything_once(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 12)

    seen: list[int] = []
    cursor = None
    while True:
        page = await list_articles(db, user_id=user_id, cursor=cursor, page_size=5)
        seen.extend(a.id for a in page.articles)
        if not page.has_more:
            break
        cursor = page.next_cursor

    assert len(seen) == 12
    assert len(set(seen)) == 12


async def test_new_article_during_pagination_does_not_duplicate(db, clock):
    """这是 OFFSET 分页会出错的地方。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 6)

    first = await list_articles(db, user_id=user_id, page_size=3)
    assert first.has_more

    # 翻页途中入库一篇更新的文章
    clock.advance(hours=100)
    await add_articles(db, clock, feed_id, 1)
    clock.advance(hours=-100)

    second = await list_articles(db, user_id=user_id, cursor=first.next_cursor, page_size=3)
    overlap = {a.id for a in first.articles} & {a.id for a in second.articles}
    assert overlap == set()


async def test_page_size_is_capped(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 5)

    page = await list_articles(db, user_id=user_id, page_size=100000)
    assert len(page.articles) == 5


@pytest.mark.parametrize("raw,expected", [(None, 50), (0, 50), (-1, 50), (10, 10), (9999, MAX_PAGE_SIZE)])
def test_clamp_page_size(raw, expected):
    assert clamp_page_size(raw) == expected


async def test_broken_cursor_starts_from_beginning(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 3)

    page = await list_articles(db, user_id=user_id, cursor="垃圾游标")
    assert len(page.articles) == 3


# ---------- 可见性 ----------


async def test_private_feed_invisible_to_others(db, clock):
    """spec 5.4：搜索与目录都不返回他人私有源。"""
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    private_feed = await make_feed(db, clock, "https://example.com/private", "private", alice)
    await subscribe(db, user_id=alice, feed_id=private_feed, now=clock.now())
    await subscribe(db, user_id=bob, feed_id=private_feed, now=clock.now())
    await add_articles(db, clock, private_feed, 2)

    alice_page = await list_articles(db, user_id=alice)
    bob_page = await list_articles(db, user_id=bob)
    assert len(alice_page.articles) == 2
    assert bob_page.articles == []


async def test_article_detail_respects_visibility(db, clock):
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    private_feed = await make_feed(db, clock, "https://example.com/private", "private", alice)
    await subscribe(db, user_id=alice, feed_id=private_feed, now=clock.now())
    ids = await add_articles(db, clock, private_feed, 1)

    assert await article_for_user(db, user_id=alice, article_id=ids[0]) is not None
    assert await article_for_user(db, user_id=bob, article_id=ids[0]) is None


async def test_article_detail_requires_subscription(db, clock):
    """公共源但没订阅，同样不该看到。"""
    alice = await make_user(db, "alice@e.com")
    feed_id = await make_feed(db, clock)
    ids = await add_articles(db, clock, feed_id, 1)

    assert await article_for_user(db, user_id=alice, article_id=ids[0]) is None


async def test_article_state_is_reflected(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_articles(db, clock, feed_id, 2)
    await state.set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_favorite=True)

    page = await list_articles(db, user_id=user_id)
    by_id = {a.id: a for a in page.articles}
    assert by_id[ids[0]].is_favorite is True
    assert by_id[ids[1]].is_favorite is False


async def test_custom_title_overrides_feed_title(db, clock):
    from airss.reader.subscriptions import set_custom_title

    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 1)
    await set_custom_title(db, user_id=user_id, feed_id=feed_id, custom_title="我叫它这个")

    page = await list_articles(db, user_id=user_id)
    assert page.articles[0].feed_title == "我叫它这个"


async def test_published_at_is_timezone_aware(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_articles(db, clock, feed_id, 1)

    page = await list_articles(db, user_id=user_id)
    moment = page.articles[0].published_at
    assert moment.tzinfo is not None
    assert moment == datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------- 列表内字面搜索 ----------


async def add_titled(db, clock, feed_id: int, titles: list[str]) -> list[int]:
    """按给定标题造文章，用于搜索测试。"""
    feed = await get_feed(db, feed_id)
    assert feed is not None
    ids: list[int] = []
    for i, title in enumerate(titles):
        moment = clock.now() + timedelta(hours=i)
        result = await save_entries(
            db,
            feed,
            [
                RawEntry(
                    title=title,
                    url=f"https://example.com/{feed_id}/t{i}",
                    published_at=moment,
                )
            ],
            now=moment,
        )
        ids.extend(result.new_article_ids)
    return ids


async def test_search_matches_title(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["Anthropic 发布新模型", "OpenAI 的回应", "无关新闻"])

    page = await list_articles(db, user_id=user_id, query="Anthropic")
    assert [a.title for a in page.articles] == ["Anthropic 发布新模型"]


async def test_search_is_case_insensitive_for_ascii(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["Anthropic 发布新模型", "无关新闻"])

    page = await list_articles(db, user_id=user_id, query="anthropic")
    assert len(page.articles) == 1


async def test_search_matches_summary_and_author(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None
    await save_entries(
        db,
        feed,
        [
            RawEntry(
                title="标题里没有关键词",
                url="https://example.com/sum",
                published_at=clock.now(),
                summary="摘要里提到了 Kubernetes 集群",
            ),
            RawEntry(
                title="作者命中",
                url="https://example.com/author",
                published_at=clock.now() + timedelta(hours=1),
                author="张三丰",
            ),
        ],
        now=clock.now(),
    )

    by_summary = await list_articles(db, user_id=user_id, query="Kubernetes")
    assert [a.title for a in by_summary.articles] == ["标题里没有关键词"]

    by_author = await list_articles(db, user_id=user_id, query="张三丰")
    assert [a.title for a in by_author.articles] == ["作者命中"]


async def test_search_treats_percent_as_literal(db, clock):
    """`%` 是 LIKE 通配符，不转义会把整个列表都搜出来。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["增长 100% 的方法", "完全无关"])

    page = await list_articles(db, user_id=user_id, query="100%")
    assert [a.title for a in page.articles] == ["增长 100% 的方法"]


async def test_search_treats_underscore_as_literal(db, clock):
    """`_` 匹配任意单字符，不转义时 "a_b" 会命中 "axb"。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["变量 a_b 的含义", "变量 axb 的含义"])

    page = await list_articles(db, user_id=user_id, query="a_b")
    assert [a.title for a in page.articles] == ["变量 a_b 的含义"]


async def test_search_combines_with_filter(db, clock):
    """搜索是筛选条件，与已读/收藏等过滤条件叠加，不是二选一。"""
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    ids = await add_titled(db, clock, feed_id, ["Rust 入门", "Rust 进阶", "Python 入门"])
    await state.set_state(db, user_id=user_id, article_id=ids[0], now_iso=ISO, is_read=True)

    unread = await list_articles(db, user_id=user_id, filter_=Filter.UNREAD, query="Rust")
    assert [a.title for a in unread.articles] == ["Rust 进阶"]

    all_hits = await list_articles(db, user_id=user_id, filter_=Filter.ALL, query="Rust")
    assert len(all_hits.articles) == 2


async def test_search_combines_with_scope(db, clock):
    user_id = await make_user(db)
    a = await make_feed(db, clock, "https://example.com/a")
    b = await make_feed(db, clock, "https://example.com/b")
    await subscribe(db, user_id=user_id, feed_id=a, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=b, now=clock.now())
    await add_titled(db, clock, a, ["共同关键词 一"])
    await add_titled(db, clock, b, ["共同关键词 二"])

    scoped = await list_articles(db, user_id=user_id, scope=Scope.FEED, feed_id=a, query="共同关键词")
    assert [x.title for x in scoped.articles] == ["共同关键词 一"]


async def test_empty_search_returns_everything(db, clock):
    user_id = await make_user(db)
    feed_id = await make_feed(db, clock)
    await subscribe(db, user_id=user_id, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["一", "二"])

    assert len((await list_articles(db, user_id=user_id, query="")).articles) == 2
    assert len((await list_articles(db, user_id=user_id, query="   ")).articles) == 2


async def test_search_does_not_leak_other_users_private_feeds(db, clock):
    """搜索不能绕过订阅校验——私源里的标题不该因为搜到了就出现。"""
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")
    feed_id = await make_feed(
        db, clock, "https://example.com/private", visibility="private", owner_id=alice
    )
    await subscribe(db, user_id=alice, feed_id=feed_id, now=clock.now())
    await add_titled(db, clock, feed_id, ["alice 的秘密"])

    page = await list_articles(db, user_id=bob, query="秘密")
    assert page.articles == []
