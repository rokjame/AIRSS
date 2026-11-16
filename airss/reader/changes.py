"""两层变更计数。

前端每 5 秒轮询一次，需要一个"有没有东西变了"的廉价信号。两层的理由：

- 全局 `articles` 修订号：任何新文章入库都 +1。订阅了公共源的用户靠它发现更新。
- 每用户 `change_seq`：这个用户自己的阅读状态或订阅变了才 +1。

只有全局号的话，别人取消收藏也会惊动所有人；只有用户号的话，
新文章入库时得给每个订阅者都 +1（写放大，1 万用户就是 1 万次写）。

实际轮询比较 `(article_revision, user.change_seq)` 二元组，任一变化即认为要刷新。
"""

from __future__ import annotations

import sqlite3

from airss.store.db import Database

SETTING_KEY = "article_revision"


async def article_revision(db: Database) -> int:
    row = await db.fetch_one("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,))
    return int(row["value"]) if row else 0


async def bump_article_revision(db: Database, *, now_iso: str) -> int:
    """文章入库后调用。返回新的修订号。"""
    row = await db.fetch_one("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,))
    current = int(row["value"]) if row else 0
    new_value = current + 1
    await db.execute(
        """
        INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (SETTING_KEY, str(new_value), now_iso),
    )
    return new_value


def bump_article_revision_sync(conn: sqlite3.Connection, *, now_iso: str) -> int:
    """入库事务内使用。计数必须与文章写入同一事务，否则会漏掉中间状态。"""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    current = int(row["value"]) if row else 0
    new_value = current + 1
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (SETTING_KEY, str(new_value), now_iso),
    )
    return new_value


async def user_change_seq(db: Database, user_id: int) -> int:
    row = await db.fetch_one("SELECT change_seq FROM users WHERE id = ?", (user_id,))
    return int(row["change_seq"]) if row else 0


async def bump_user_change_seq(db: Database, user_id: int) -> None:
    """用户自己的数据变了（阅读状态、订阅、分类）。不广播给其他人。"""
    await db.execute("UPDATE users SET change_seq = change_seq + 1 WHERE id = ?", (user_id,))


def bump_user_change_seq_sync(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("UPDATE users SET change_seq = change_seq + 1 WHERE id = ?", (user_id,))


async def bump_users_change_seq(db: Database, user_ids: list[int]) -> None:
    """新文章入库后给所有订阅者各 +1。

    1 万订阅者就是 1 万次 UPDATE，但那是在入库事务里的批量操作，
    比让每个用户自己去扫文章表便宜得多。
    """
    if not user_ids:
        return
    placeholders = ",".join("?" * len(user_ids))
    await db.execute(
        f"UPDATE users SET change_seq = change_seq + 1 WHERE id IN ({placeholders})",
        tuple(user_ids),
    )


def bump_users_change_seq_sync(conn: sqlite3.Connection, user_ids: list[int]) -> None:
    if not user_ids:
        return
    placeholders = ",".join("?" * len(user_ids))
    conn.execute(
        f"UPDATE users SET change_seq = change_seq + 1 WHERE id IN ({placeholders})",
        tuple(user_ids),
    )


async def subscribers_of_feeds(db: Database, feed_ids: list[int]) -> list[int]:
    """取订阅了这些源的用户 id（去重）。"""
    if not feed_ids:
        return []
    placeholders = ",".join("?" * len(feed_ids))
    rows = await db.fetch_all(
        f"SELECT DISTINCT user_id FROM subscriptions WHERE feed_id IN ({placeholders})",
        tuple(feed_ids),
    )
    return [int(row["user_id"]) for row in rows]


def subscribers_of_feeds_sync(conn: sqlite3.Connection, feed_ids: list[int]) -> list[int]:
    if not feed_ids:
        return []
    placeholders = ",".join("?" * len(feed_ids))
    rows = conn.execute(
        f"SELECT DISTINCT user_id FROM subscriptions WHERE feed_id IN ({placeholders})",
        tuple(feed_ids),
    ).fetchall()
    return [int(row["user_id"]) for row in rows]
