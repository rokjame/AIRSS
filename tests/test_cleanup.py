"""存储清理：保留期语义、多用户保护、删除边界。"""

from __future__ import annotations

from datetime import timedelta

from airss.feed import cleanup
from airss.feed.model import RawEntry
from airss.feed.store import create_feed, get_feed, save_entries
from airss.feed.urls import normalize_url

ISO = "2026-01-01T00:00:00.000000Z"


async def make_user(db, email: str = "cleaner@e.com") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), ISO),
    )
    assert row is not None
    return int(row["id"])


async def make_feed(db, clock, *, url: str = "https://example.com/feed") -> int:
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


async def add_article(db, clock, feed_id: int, *, uid: str, html: str) -> int:
    feed = await get_feed(db, feed_id)
    assert feed is not None
    result = await save_entries(
        db,
        feed,
        [
            RawEntry(
                guid=uid,
                title=f"标题 {uid}",
                url=f"https://example.com/{uid}",
                published_at=clock.now(),
                summary="摘要",
                content_html=html,
            )
        ],
        now=clock.now(),
    )
    assert len(result.new_article_ids) == 1
    return result.new_article_ids[0]


async def set_content_source(db, article_id: int, source: str) -> None:
    """直接改档位：source 是抓取端的判断结果，测试里要点明想造哪种行。"""
    await db.execute(
        "UPDATE article_contents SET source = ? WHERE article_id = ?", (source, article_id)
    )


async def state_row(
    db, *, user_id: int, article_id: int, favorite: bool = False, read_later: bool = False
) -> None:
    await db.execute(
        "INSERT INTO user_article_state "
        "(user_id, article_id, is_read, is_favorite, is_read_later, is_hidden, updated_at) "
        "VALUES (?, ?, 0, ?, ?, 0, ?)",
        (user_id, article_id, int(favorite), int(read_later), ISO),
    )


def long_html(tag: str) -> str:
    return "<p>" + tag * 300 + "</p>"


async def test_nothing_is_deleted_when_disabled(db, clock) -> None:
    user = await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="a", html=long_html("正文"))
    await set_content_source(db, article, "fetch")
    await state_row(db, user_id=user, article_id=article)
    clock.advance(days=400)

    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 0
    assert report.articles_deleted == 0
    row = await db.fetch_one(
        "SELECT 1 AS x FROM article_contents WHERE article_id = ?", (article,)
    )
    assert row is not None


async def test_fetch_content_expires_but_feed_content_stays(db, clock) -> None:
    """只清 source='fetch'：那是可重抓的；源给的全文删了就没了。"""
    await make_user(db)
    feed_id = await make_feed(db, clock)
    fetched = await add_article(db, clock, feed_id, uid="fetched", html=long_html("甲"))
    from_feed = await add_article(db, clock, feed_id, uid="feed", html=long_html("乙"))
    excerpt = await add_article(db, clock, feed_id, uid="excerpt", html="<p>短</p>")
    await set_content_source(db, fetched, "fetch")
    await set_content_source(db, from_feed, "feed")
    await set_content_source(db, excerpt, "excerpt")

    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=60)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 1
    remaining = {
        int(row["article_id"])
        for row in await db.fetch_all("SELECT article_id FROM article_contents")
    }
    assert remaining == {from_feed, excerpt}


async def test_young_content_is_kept(db, clock) -> None:
    await make_user(db)
    feed_id = await make_feed(db, clock)
    fresh = await add_article(db, clock, feed_id, uid="fresh", html=long_html("新"))
    await set_content_source(db, fresh, "fetch")

    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=10)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 0


async def test_any_users_favorite_protects_the_article(db, clock) -> None:
    """多用户保护：A 收藏了，B 触发清理也不能动。"""
    alice = await make_user(db, "alice@e.com")
    await make_user(db, "bob@e.com")
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="shared", html=long_html("共"))
    await set_content_source(db, article, "fetch")
    await state_row(db, user_id=alice, article_id=article, favorite=True)

    await cleanup.save_config(db, enabled=True, content_days=30, article_days=30)
    clock.advance(days=100)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 0
    assert report.articles_deleted == 0
    assert report.protected_articles == 1
    assert await db.fetch_one("SELECT 1 AS x FROM articles WHERE id = ?", (article,))


async def test_read_later_also_protects(db, clock) -> None:
    user = await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="later", html=long_html("稍"))
    await set_content_source(db, article, "fetch")
    await state_row(db, user_id=user, article_id=article, read_later=True)

    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 0


async def test_hidden_article_is_not_protected(db, clock) -> None:
    """隐藏是"我不想再看到它"，不是"我要留着"。"""
    user = await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="hidden", html=long_html("隐"))
    await set_content_source(db, article, "fetch")
    await db.execute(
        "INSERT INTO user_article_state "
        "(user_id, article_id, is_read, is_favorite, is_read_later, is_hidden, updated_at) "
        "VALUES (?, ?, 0, 0, 0, 1, ?)",
        (user, article, ISO),
    )

    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 1


async def test_knowledge_base_document_protects_article(db, clock) -> None:
    user = await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="doc", html=long_html("库"))
    await set_content_source(db, article, "fetch")
    await db.execute(
        "INSERT INTO documents "
        "(user_id, title, source_type, origin, reason, article_id, byte_size, created_at) "
        "VALUES (?, '存档', 'article', NULL, 'favorite', ?, 100, ?)",
        (user, article, ISO),
    )

    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)
    report = await cleanup.run(db, now=clock.now())

    assert report.contents_deleted == 0


async def test_article_retention_deletes_rows(db, clock) -> None:
    await make_user(db)
    feed_id = await make_feed(db, clock)
    old = await add_article(db, clock, feed_id, uid="old", html=long_html("旧"))
    await set_content_source(db, old, "feed")
    await cleanup.save_config(db, enabled=True, content_days=0, article_days=30)
    clock.advance(days=100)

    report = await cleanup.run(db, now=clock.now())

    assert report.articles_deleted == 1
    assert await db.fetch_one("SELECT 1 AS x FROM articles WHERE id = ?", (old,)) is None
    # 正文靠外键级联清掉，不该留下孤儿行
    assert await db.fetch_one(
        "SELECT 1 AS x FROM article_contents WHERE article_id = ?", (old,)
    ) is None


async def test_dry_run_reports_without_deleting(db, clock) -> None:
    await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="dry", html=long_html("干"))
    await set_content_source(db, article, "fetch")
    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)

    report = await cleanup.preview(db, now=clock.now())

    assert report.dry_run is True
    assert report.cleanable_contents == 1
    assert report.contents_deleted == 0
    assert await db.fetch_one(
        "SELECT 1 AS x FROM article_contents WHERE article_id = ?", (article,)
    )


async def test_never_deletes_more_than_batch_size(db, clock) -> None:
    """一批最多 MAX_PER_RUN 条，剩下的留给下一轮。"""
    await make_user(db)
    feed_id = await make_feed(db, clock)
    ids = [
        await add_article(db, clock, feed_id, uid=f"u{index}", html=long_html("批"))
        for index in range(cleanup.MAX_PER_RUN + 5)
    ]
    await db.execute("UPDATE article_contents SET source = 'fetch'")
    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)

    first = await cleanup.run(db, now=clock.now())
    assert first.contents_deleted == cleanup.MAX_PER_RUN
    assert await db.fetch_one(
        "SELECT COUNT(*) AS n FROM article_contents WHERE source = 'fetch'"
    ) is not None

    second = await cleanup.run(db, now=clock.now())
    assert second.contents_deleted == 5
    del ids


async def test_config_roundtrip_and_bad_values(db, clock) -> None:
    config = await cleanup.load_config(db)
    assert config.enabled is False
    assert config.content_retention_days == cleanup.DEFAULT_CONTENT_DAYS
    assert config.article_retention_days == 0
    assert config.active is False

    await cleanup.save_config(db, enabled=True, content_days=7, article_days=90)
    config = await cleanup.load_config(db)
    assert (config.enabled, config.content_retention_days, config.article_retention_days) == (
        True,
        7,
        90,
    )
    assert config.active is True

    # 坏值不能把服务弄崩，回落到默认
    await db.execute("UPDATE settings SET value = 'неделя' WHERE key = ?", (cleanup.KEY_CONTENT_DAYS,))
    config = await cleanup.load_config(db)
    assert config.content_retention_days == cleanup.DEFAULT_CONTENT_DAYS

    # 两个保留期都 0 等于没开
    await cleanup.save_config(db, enabled=True, content_days=0, article_days=0)
    assert (await cleanup.load_config(db)).active is False


async def test_stats_and_last_report(db, clock) -> None:
    await make_user(db)
    feed_id = await make_feed(db, clock)
    article = await add_article(db, clock, feed_id, uid="stat", html=long_html("统"))
    await set_content_source(db, article, "fetch")
    await cleanup.save_config(db, enabled=True, content_days=30)
    clock.advance(days=100)

    snapshot = await cleanup.stats(db, now=clock.now())
    assert snapshot["cleanable_contents"] == 1
    assert snapshot["last_report"] is None

    await cleanup.run(db, now=clock.now())
    snapshot = await cleanup.stats(db, now=clock.now())
    assert snapshot["last_run_at"] is not None
    previous = await cleanup.last_report(db)
    assert previous is not None
    assert previous.contents_deleted == 1


async def test_stats_survives_corrupt_last_report(db, clock) -> None:
    await cleanup.save_config(db, enabled=True, content_days=30)
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
        (cleanup.KEY_LAST_REPORT, "not json", ISO),
    )
    assert await cleanup.last_report(db) is None
    snapshot = await cleanup.stats(db, now=clock.now())
    assert snapshot["last_report"] is None


def test_retention_window_is_in_days(clock) -> None:
    """保留期单位是"天"，不是 "×24 小时" 之外的别的东西。"""
    assert timedelta(days=cleanup.DEFAULT_CONTENT_DAYS) == timedelta(days=30)
