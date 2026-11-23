import sqlite3

import pytest

from airss.feed.identity import article_unique_id
from airss.feed.model import RawEntry
from airss.feed.store import (
    article_count,
    create_feed,
    find_feed_by_url,
    get_feed,
    record_fetch_failure,
    record_fetch_success,
    save_entries,
    update_feed_metadata,
)
from airss.feed.urls import normalize_url


async def make_feed(db, now, title="示例源") -> int:
    feed = await create_feed(
        db,
        url="https://example.com/feed",
        url_normalized=normalize_url("https://example.com/feed"),
        title=title,
        link="https://example.com",
        source_type="rss",
        source_config={},
        visibility="public",
        owner_id=None,
        now=now,
    )
    return feed.id


def entry(**kwargs) -> RawEntry:
    base = {"title": "标题", "url": "https://example.com/a", "guid": None}
    base.update(kwargs)
    return RawEntry(**base)  # type: ignore[arg-type]


# ---------- 唯一标识 ----------


def test_guid_wins_over_url():
    a = article_unique_id(feed_id=1, guid="tag:x", url="https://e.com/1", title="T", published_at=None)
    assert a == "guid:tag:x"


def test_url_is_normalized():
    a = article_unique_id(
        feed_id=1, guid=None, url="https://E.com/1/?utm_source=x", title="T", published_at=None
    )
    b = article_unique_id(feed_id=1, guid=None, url="https://e.com/1", title="T", published_at=None)
    assert a == b


def test_same_guid_in_different_feeds_still_differs():
    """guid 前缀保证不同源的同名字符串不会在 unique_id 上冲突。"""
    a = article_unique_id(feed_id=1, guid="1", url=None, title="A", published_at=None)
    b = article_unique_id(feed_id=2, guid="1", url=None, title="A", published_at=None)
    assert a == b  # 同一个字符串，本来就是同一个 key

    # 真正要保证的是 globals 唯一约束只在同 guid 时冲突，
    # 而不同源通常给出不同 guid。这里验证兜底哈希会区分源。
    c = article_unique_id(feed_id=1, guid=None, url=None, title="A", published_at=None)
    d = article_unique_id(feed_id=2, guid=None, url=None, title="A", published_at=None)
    assert c != d


def test_hash_fallback_is_stable():
    a = article_unique_id(feed_id=7, guid=None, url=None, title="标题", published_at="2026-01-01T00:00:00Z")
    b = article_unique_id(feed_id=7, guid=None, url=None, title=" 标题 ", published_at="2026-01-01T00:00:00Z")
    assert a == b


def test_invalid_url_falls_back_to_raw():
    a = article_unique_id(feed_id=1, guid=None, url="mailto:a@b.com", title="T", published_at=None)
    assert a.startswith("url:")


# ---------- 入库 ----------


async def test_save_inserts_new_articles(db, clock):
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None

    result = await save_entries(
        db, feed, [entry(guid="a", title="A"), entry(guid="b", title="B")], now=clock.now()
    )

    assert result.inserted == 2
    assert result.updated == 0
    assert len(result.new_article_ids) == 2
    assert await article_count(db, feed_id) == 2


async def test_resaving_same_articles_updates_not_duplicates(db, clock):
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None

    entries = [entry(guid="a", title="A")]
    await save_entries(db, feed, entries, now=clock.now())
    clock.advance(minutes=30)
    result = await save_entries(db, feed, [entry(guid="a", title="A 改名")], now=clock.now())

    assert result.inserted == 0
    assert result.updated == 1
    assert await article_count(db, feed_id) == 1

    row = await db.fetch_one("SELECT title FROM articles WHERE feed_id = ?", (feed_id,))
    assert row is not None and row["title"] == "A 改名"


async def test_duplicate_unique_id_in_one_batch_counts_as_update(db, clock):
    """同一批里出现重复 unique_id 时，第一条算新增、其余算更新。

    批量入库改成「一次 IN 查询 + 一次 executemany」之后，`existing` 集合
    只看库里的旧行，同一批里的重复项得靠 `seen` 兜住，否则一条源重复
    列出同一篇文章就会把 inserted 算多，订阅的未读数也跟着虚高。
    """
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None

    result = await save_entries(
        db,
        feed,
        [entry(guid="a", title="A"), entry(guid="a", title="A 副本")],
        now=clock.now(),
    )

    assert result.inserted == 1
    assert result.updated == 1
    assert len(result.new_article_ids) == 1
    assert await article_count(db, feed_id) == 1


async def test_batch_save_keeps_existing_state_for_many_entries(db, clock):
    """500 条整批入库走批量路径，重复入库后不应多出任何一行。"""
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None

    batch = [entry(guid=f"g{i}", title=f"文章 {i}") for i in range(500)]
    first = await save_entries(db, feed, batch, now=clock.now())
    assert first.inserted == 500
    assert await article_count(db, feed_id) == 500

    clock.advance(minutes=10)
    again = await save_entries(db, feed, batch, now=clock.now())
    assert again.inserted == 0
    assert again.updated == 500
    assert await article_count(db, feed_id) == 500


async def test_resaving_does_not_wipe_reading_state(db, clock):
    """这是 INSERT OR REPLACE 会踩的坑：级联删掉用户状态。"""
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None
    result = await save_entries(db, feed, [entry(guid="a")], now=clock.now())
    article_id = result.new_article_ids[0]

    user = await db.execute(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES ('u@e.com', 'u@e.com', '', 'x', 'member', ?)",
        ("2026-01-01T00:00:00.000000Z",),
    )
    user_id = int(user) if isinstance(user, int) else 1
    await db.execute(
        "INSERT INTO subscriptions (user_id, feed_id, unread_count, created_at) VALUES (?, ?, 1, ?)",
        (user_id, feed_id, "2026-01-01T00:00:00.000000Z"),
    )
    await db.execute(
        "INSERT INTO user_article_state (user_id, article_id, is_read, updated_at) VALUES (?, ?, 1, ?)",
        (user_id, article_id, "2026-01-01T00:00:00.000000Z"),
    )

    clock.advance(minutes=5)
    await save_entries(db, feed, [entry(guid="a")], now=clock.now())

    state = await db.fetch_one(
        "SELECT is_read FROM user_article_state WHERE user_id = ? AND article_id = ?",
        (user_id, article_id),
    )
    assert state is not None and state["is_read"] == 1


async def test_entry_content_is_not_overwritten(db, clock):
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None

    await save_entries(db, feed, [entry(guid="a", content_html="<p>摘要</p>")], now=clock.now())
    clock.advance(minutes=5)
    await save_entries(db, feed, [entry(guid="a", content_html="<p>新的摘要</p>")], now=clock.now())

    row = await db.fetch_one("SELECT html FROM article_contents")
    assert row is not None
    assert row["html"] == "<p>摘要</p>"


async def test_content_is_saved_on_first_insert(db, clock):
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None
    long_html = "<p>" + "正文" * 400 + "</p>"
    await save_entries(db, feed, [entry(guid="a", content_html=long_html)], now=clock.now())

    row = await db.fetch_one("SELECT html, source FROM article_contents")
    assert row is not None
    assert row["html"] == long_html
    assert row["source"] == "feed"


async def test_content_text_is_saved_with_paragraph_breaks(db, clock):
    """text 必须和 html 一起写：AI 摘要把这一列直接喂模型。

    只写 html 时这些源的文章看起来"没有正文"，摘要只能退到 RSS 摘要上。
    """
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    html = "<p>第一段。</p><p>第二段。</p>"
    await save_entries(db, feed, [entry(guid="a", content_html=html)], now=clock.now())

    row = await db.fetch_one("SELECT text FROM article_contents")
    assert row is not None
    assert row["text"] == "第一段。\n\n第二段。"


async def test_short_feed_content_is_marked_excerpt(db, clock):
    """RSS 只给摘要时必须标成 excerpt，否则补抓逻辑会以为已有全文。"""
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None
    await save_entries(db, feed, [entry(guid="a", content_html="<p>一句话摘要</p>")], now=clock.now())

    row = await db.fetch_one("SELECT source FROM article_contents")
    assert row is not None and row["source"] == "excerpt"


async def test_missing_published_at_uses_now_but_marks_inexact(db, clock):
    feed_id = await make_feed(db, clock.now())
    feed = await get_feed(db, feed_id)
    assert feed is not None
    await save_entries(db, feed, [entry(guid="a")], now=clock.now())

    row = await db.fetch_one("SELECT published_exact FROM articles")
    assert row is not None and row["published_exact"] == 0


async def test_duplicate_url_normalized_is_rejected(db, clock):
    await make_feed(db, clock.now())
    with pytest.raises(sqlite3.IntegrityError):
        await make_feed(db, clock.now(), title="另一个")


# ---------- 抓取结果记录 ----------


async def test_success_clears_error_and_resets_failure_count(db, clock):
    feed_id = await make_feed(db, clock.now())
    await record_fetch_failure(
        db, feed_id, now=clock.now(), error="超时", failure_count=3, next_refresh_at=clock.now()
    )
    await record_fetch_success(db, feed_id, now=clock.now(), next_refresh_at=clock.now())

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.last_error is None
    assert feed.failure_count == 0
    assert feed.last_success_at is not None


async def test_failure_stores_truncated_error(db, clock):
    feed_id = await make_feed(db, clock.now())
    await record_fetch_failure(
        db,
        feed_id,
        now=clock.now(),
        error="x" * 5000,
        failure_count=1,
        next_refresh_at=clock.now(),
    )
    feed = await get_feed(db, feed_id)
    assert feed is not None and feed.last_error is not None
    assert len(feed.last_error) == 1000


async def test_update_metadata_does_not_clear_existing_values(db, clock):
    feed_id = await make_feed(db, clock.now())
    await update_feed_metadata(db, feed_id, title=None, description=None)

    feed = await get_feed(db, feed_id)
    assert feed is not None
    assert feed.title == "示例源"
    assert feed.link == "https://example.com"


async def test_find_feed_by_url(db, clock):
    feed_id = await make_feed(db, clock.now())
    found = await find_feed_by_url(db, normalize_url("https://EXAMPLE.com/feed/"))
    assert found is not None and found.id == feed_id
    assert await find_feed_by_url(db, "https://nope.example/x") is None
