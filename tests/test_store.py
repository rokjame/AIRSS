import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from airss.store import Database, FrozenClock, from_iso, migrate, to_iso
from airss.store.migrate import assert_not_downgraded, current_version, migrate as run_migrate


@pytest.fixture
def db(tmp_path: Path):
    database = Database(tmp_path / "test.db")
    database.connect()
    migrate(database.write_conn)
    yield database
    database.close()


def test_pragmas_are_applied(db: Database):
    conn = db.read_conn()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_write_connection_has_no_implicit_transactions(db: Database):
    """isolation_level=None 时，裸 execute 不会留下未提交的事务。"""
    db.write_conn.execute("SELECT 1").fetchone()
    assert db.write_conn.in_transaction is False


def test_all_expected_tables_exist(db: Database):
    expected = {
        "users",
        "sessions",
        "feeds",
        "articles",
        "article_contents",
        "subscriptions",
        "user_article_state",
        "article_tags",
        "entities",
        "article_entities",
        "ai_cache",
        "ai_usage",
        "ai_jobs",
        "documents",
        "document_chunks",
        "article_vectors",
        "settings",
    }
    rows = db.read_conn().execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    actual = {row["name"] for row in rows}
    assert expected <= actual


def test_migration_is_idempotent(tmp_path: Path):
    path = tmp_path / "idem.db"
    first = Database(path)
    first.connect()
    try:
        version_after_first = migrate(first.write_conn)
        schema_after_first = _schema_snapshot(first.write_conn)
    finally:
        first.close()

    second = Database(path)
    second.connect()
    try:
        version_after_second = migrate(second.write_conn)
        schema_after_second = _schema_snapshot(second.write_conn)
    finally:
        second.close()

    assert version_after_first == version_after_second
    assert schema_after_first == schema_after_second


def _schema_snapshot(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
        "ORDER BY type, name"
    ).fetchall()
    return [(row["type"], row["name"]) for row in rows]


def test_version_guard_rejects_future_schema(db: Database):
    db.write_conn.execute("PRAGMA user_version = 999")
    with pytest.raises(RuntimeError, match="高于本程序支持"):
        assert_not_downgraded(db.write_conn)
    db.write_conn.execute("PRAGMA user_version = 1")


def test_foreign_keys_are_enforced(db: Database):
    now = to_iso(datetime.now(timezone.utc))
    with pytest.raises(sqlite3.IntegrityError):
        db.write_conn.execute(
            "INSERT INTO subscriptions (user_id, feed_id, created_at) VALUES (?, ?, ?)",
            (999, 999, now),
        )


def test_check_constraint_on_feed_visibility(db: Database):
    now = to_iso(datetime.now(timezone.utc))
    # 公共源不该有 owner
    with pytest.raises(sqlite3.IntegrityError):
        db.write_conn.execute(
            "INSERT INTO feeds (url_normalized, url, visibility, owner_id, created_at)"
            " VALUES (?, ?, 'public', 1, ?)",
            ("https://a.example/feed", "https://a.example/feed", now),
        )


def test_clock_is_injectable_and_deterministic():
    clock = FrozenClock()
    first = to_iso(clock.now())
    second = to_iso(clock.now())
    assert first == second

    clock.advance(days=1)
    assert to_iso(clock.now()) != first


def test_iso_roundtrip_keeps_utc():
    original = datetime(2026, 3, 4, 5, 6, 7, 123456, tzinfo=timezone.utc)
    restored = from_iso(to_iso(original))
    assert restored == original
    assert restored.tzinfo is not None


def test_iso_rejects_naive_datetime():
    with pytest.raises(ValueError, match="必须带时区"):
        to_iso(datetime(2026, 1, 1))


def test_iso_sorts_chronologically_as_text():
    early = to_iso(datetime(2026, 1, 1, tzinfo=timezone.utc))
    late = to_iso(datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert early < late


def test_v11_replaces_state_indexes_with_partial_ones(db: Database):
    """`is_read` 的索引必须消失、收藏与稍后读必须变成部分索引。

    这条断言盯的是「索引形态」而不是「查询耗时」：形态一错，10 万篇规模下
    收藏列表就从 0.07ms 退回 37ms，而单测里那点数据永远测不出来。
    """
    rows = db.read_conn().execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='user_article_state'"
    ).fetchall()
    by_name = {row["name"]: (row["sql"] or "") for row in rows}

    # 未读是稠密条件，部分索引 WHERE is_read = 0 反而更慢，所以这张表
    # 不该再有任何建在 is_read 上的索引。注意不能用 `"is_read" in sql` 判断：
    # `WHERE is_read_later = 1` 里也含这个子串，只会得到假阳性。
    assert "idx_state_user_read" not in by_name
    assert not any("(user_id, is_read)" in sql for sql in by_name.values())
    assert not any("WHERE is_read = " in sql for sql in by_name.values())

    assert "WHERE is_favorite = 1" in by_name["idx_state_user_favorite"]
    assert "WHERE is_read_later = 1" in by_name["idx_state_user_readlater"]


async def test_optimize_runs_and_leaves_data_intact(db: Database):
    """`PRAGMA optimize` 要能在写锁内跑完，且不动业务数据。

    统计没过期时它只是一次极轻的检查；这里验证的是它不会报错、
    不会开事务、也不会把已有行弄丢。
    """
    now = to_iso(datetime.now(timezone.utc))
    db.write_conn.execute(
        "INSERT INTO feeds (url_normalized, url, visibility, created_at)"
        " VALUES (?, ?, 'public', ?)",
        ("https://opt.example/feed", "https://opt.example/feed", now),
    )
    before = db.read_conn().execute("SELECT count(*) FROM feeds").fetchone()[0]

    await db.optimize()

    after = db.read_conn().execute("SELECT count(*) FROM feeds").fetchone()[0]
    assert after == before
    assert db.write_conn.in_transaction is False
