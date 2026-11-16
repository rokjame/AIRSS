import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from airss.store import Database, migrate, to_iso


@pytest.fixture
async def db(tmp_path: Path):
    database = Database(tmp_path / "concurrency.db")
    database.connect()
    migrate(database.write_conn)
    yield database
    database.close()


@pytest.fixture
def seeded(db: Database):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO users (email, email_lower, password_hash, role, created_at)"
            " VALUES ('a@example.com', 'a@example.com', 'x', 'admin', ?)",
            (to_iso(now),),
        )
        conn.execute(
            "INSERT INTO feeds (url_normalized, url, visibility, created_at)"
            " VALUES ('https://a.example/feed', 'https://a.example/feed', 'public', ?)",
            (to_iso(now),),
        )
        for index in range(50):
            conn.execute(
                "INSERT INTO articles (feed_id, unique_id, title, published_at, fetched_at)"
                " VALUES (1, ?, ?, ?, ?)",
                (
                    f"id-{index}",
                    f"标题 {index}",
                    to_iso(now + timedelta(minutes=index)),
                    to_iso(now),
                ),
            )
    return db


async def test_concurrent_writes_do_not_deadlock(seeded: Database):
    """8 个协程同时写入，每个写 20 行；全部成功且行数正确。"""

    async def writer(worker: int) -> None:
        for index in range(20):
            await seeded.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (f"w{worker}-{index}", str(index), to_iso(datetime.now(timezone.utc))),
            )

    await asyncio.gather(*(writer(w) for w in range(8)))

    row = await seeded.fetch_one("SELECT COUNT(*) AS n FROM settings")
    assert row["n"] == 160


async def test_concurrent_readers_during_write(seeded: Database):
    """写事务进行时读连接仍可读到旧快照，不会被写锁阻塞。"""
    done = asyncio.Event()

    async def writer() -> None:
        await seeded.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES ('w', '1', 'x')"
        )
        done.set()

    async def reader() -> int:
        while not done.is_set():
            row = await seeded.fetch_one("SELECT COUNT(*) AS n FROM articles")
            assert row["n"] == 50
            await asyncio.sleep(0)
        return 1

    await asyncio.gather(writer(), *[reader() for _ in range(4)])


async def test_transaction_rolls_back_on_error(seeded: Database):
    def failing(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES ('keep', '1', 'x')"
        )
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await seeded.run_write(failing)

    row = await seeded.fetch_one("SELECT COUNT(*) AS n FROM settings WHERE key='keep'")
    assert row["n"] == 0


async def test_batch_insert_is_all_or_nothing(seeded: Database):
    rows = [
        ("ok-1", "1", to_iso(datetime.now(timezone.utc))),
        ("ok-2", "2", to_iso(datetime.now(timezone.utc))),
        ("ok-3", None, to_iso(datetime.now(timezone.utc))),  # value NOT NULL 违约
    ]
    with pytest.raises(sqlite3.IntegrityError):
        await seeded.execute_many(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)", rows
        )

    row = await seeded.fetch_one("SELECT COUNT(*) AS n FROM settings")
    assert row["n"] == 0


async def test_feed_list_query_uses_index(seeded: Database):
    plan = _plan(
        seeded,
        "SELECT a.id FROM articles a WHERE a.feed_id = ? "
        "ORDER BY a.published_at DESC, a.id DESC LIMIT 50",
        (1,),
    )
    assert "idx_articles_feed_published" in plan
    assert "SCAN articles" not in plan


async def test_global_list_query_uses_index(seeded: Database):
    plan = _plan(
        seeded,
        "SELECT a.id FROM articles a "
        "ORDER BY a.published_at DESC, a.id DESC LIMIT 50",
        (),
    )
    assert "idx_articles_published" in plan


async def test_subscription_lookup_uses_index(seeded: Database):
    """订阅表的主键是 (user_id, feed_id)，按 user_id 前缀查询直接用主键索引。"""
    plan = _plan(
        seeded,
        "SELECT feed_id FROM subscriptions WHERE user_id = ?",
        (1,),
    )
    assert "USING" in plan and "INDEX" in plan
    assert "SCAN subscriptions" not in plan


async def test_unread_join_uses_indexes(seeded: Database):
    """未读过滤的 LEFT JOIN 两侧都要走索引，不能退化成全表扫。"""
    plan = _plan(
        seeded,
        "SELECT a.id FROM articles a "
        "LEFT JOIN user_article_state s ON s.article_id = a.id AND s.user_id = ? "
        "WHERE a.feed_id = ? AND (s.is_read IS NULL OR s.is_read = 0) "
        "ORDER BY a.published_at DESC, a.id DESC LIMIT 50",
        (1, 1),
    )
    assert "idx_articles_feed_published" in plan
    assert "sqlite_autoindex_user_article_state_1" in plan
    assert "SCAN a" not in plan


async def test_chunk_lookup_uses_index(seeded: Database):
    plan = _plan(
        seeded,
        "SELECT text FROM document_chunks WHERE document_id = ? ORDER BY seq",
        (1,),
    )
    assert "USING" in plan and "INDEX" in plan


def _plan(db: Database, sql: str, params: tuple) -> str:
    rows = db.read_conn().execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    return " | ".join(str(row["detail"]) for row in rows)
