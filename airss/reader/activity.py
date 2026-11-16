"""应用内通知。

日志文件只有能登服务器的人看得到。源连续抓取失败、自动清理删掉一批正文
缓存，这些事用户都该知道，却不该靠他去翻 stderr。

**只记「没有人主动触发、却会影响到他」的事件。** 用户自己点的操作有即时
反馈，塞进通知栏只会把真正重要的消息淹掉。

按用户存而不是全局一份：同一个公共源抓取失败，订阅了它的人各看各的，
没订阅的人不该被打扰。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.store.clock import from_iso, to_iso
from airss.store.db import Database

KIND_FEED_FAILURE = "feed_failure"
KIND_FEED_RECOVERED = "feed_recovered"
KIND_CLEANUP = "cleanup"

LEVEL_INFO = "info"
LEVEL_WARNING = "warning"
LEVEL_ERROR = "error"
LEVELS = frozenset({LEVEL_INFO, LEVEL_WARNING, LEVEL_ERROR})

# 连续失败到第几次才提醒。第一次失败多半是网络抖动，刷新一下就好；
# 到第三次还没成功，才值得让人去检查源地址。
FAILURE_NOTIFY_AT = 3

# 每人最多保留多少条。再多也不会有人翻，只会让「全部已读」按钮形同虚设。
MAX_KEEP_PER_USER = 200

TITLE_LIMIT = 200
DETAIL_LIMIT = 2000
LINK_LIMIT = 500

DEFAULT_LIMIT = 40
MAX_LIMIT = 100


@dataclass(frozen=True)
class Entry:
    id: int
    kind: str
    level: str
    title: str
    detail: str
    link: str | None
    created_at: datetime
    read: bool

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "level": self.level,
            "title": self.title,
            "detail": self.detail,
            "link": self.link,
            "created_at": to_iso(self.created_at),
            "read": self.read,
        }


def _clip(value: str, limit: int) -> str:
    text = value.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _insert_sync(
    conn: sqlite3.Connection,
    rows: list[tuple[int, str, str, str, str, str | None, str]],
) -> None:
    conn.executemany(
        """
        INSERT INTO activity_log (user_id, kind, level, title, detail, link, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _prune_sync(conn: sqlite3.Connection, user_id: int, keep: int) -> None:
    """删掉排在第 keep 条之后的历史。

    用 id 而不是 created_at 排序：同一秒内写进来的多条要有稳定顺序，
    否则按时间截断会随机留一半。
    """
    conn.execute(
        """
        DELETE FROM activity_log
         WHERE user_id = ?
           AND id NOT IN (
               SELECT id FROM activity_log
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
           )
        """,
        (user_id, user_id, keep),
    )


async def record(
    db: Database,
    *,
    user_ids: list[int],
    kind: str,
    level: str,
    title: str,
    detail: str = "",
    link: str | None = None,
    now: datetime,
    coalesce: bool = False,
) -> int:
    """给一批用户各记一条通知。返回实际写入的条数。

    `coalesce=True` 表示同一用户已有同 kind 的未读通知时跳过本次——
    每小时跑一次的清理不应该每跑一次就多一条。
    """
    if not user_ids or level not in LEVELS:
        return 0

    targets = sorted({int(uid) for uid in user_ids})
    clean_title = _clip(title, TITLE_LIMIT)
    clean_detail = _clip(detail, DETAIL_LIMIT) if detail else ""
    clean_link = _clip(link, LINK_LIMIT) if link else None
    stamp = to_iso(now)

    def _work(conn: sqlite3.Connection) -> int:
        pending = targets
        if coalesce:
            placeholders = ",".join("?" * len(targets))
            existing = {
                int(row["user_id"])
                for row in conn.execute(
                    f"""
                    SELECT DISTINCT user_id FROM activity_log
                     WHERE user_id IN ({placeholders})
                       AND kind = ?
                       AND read_at IS NULL
                    """,
                    (*targets, kind),
                ).fetchall()
            }
            pending = [uid for uid in targets if uid not in existing]
        if not pending:
            return 0
        _insert_sync(
            conn,
            [
                (uid, kind, level, clean_title, clean_detail, clean_link, stamp)
                for uid in pending
            ],
        )
        for uid in pending:
            _prune_sync(conn, uid, MAX_KEEP_PER_USER)
        return len(pending)

    return int(await db.run_write(_work))


def _row_to_entry(row: sqlite3.Row) -> Entry:
    return Entry(
        id=int(row["id"]),
        kind=str(row["kind"]),
        level=str(row["level"]),
        title=str(row["title"]),
        detail=str(row["detail"]),
        link=str(row["link"]) if row["link"] is not None else None,
        created_at=from_iso(str(row["created_at"])),
        read=row["read_at"] is not None,
    )


async def list_entries(
    db: Database,
    *,
    user_id: int,
    limit: int = DEFAULT_LIMIT,
    cursor: int | None = None,
    unread_only: bool = False,
) -> tuple[list[Entry], int | None]:
    """按时间倒序取一页。返回 (条目, 下一页游标)。

    游标用自增 id 而不是时间：一批通知可能在同一毫秒内写下，
    按时间翻页会漏掉或重复。
    """
    size = max(1, min(int(limit), MAX_LIMIT))
    clauses = ["user_id = ?"]
    params: list[object] = [user_id]
    if unread_only:
        clauses.append("read_at IS NULL")
    if cursor is not None:
        clauses.append("id < ?")
        params.append(int(cursor))

    rows = await db.fetch_all(
        f"""
        SELECT * FROM activity_log
         WHERE {" AND ".join(clauses)}
         ORDER BY id DESC
         LIMIT ?
        """,
        (*params, size + 1),
    )
    entries = [_row_to_entry(row) for row in rows[:size]]
    next_cursor = entries[-1].id if len(rows) > size and entries else None
    return entries, next_cursor


async def unread_count(db: Database, *, user_id: int) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM activity_log WHERE user_id = ? AND read_at IS NULL",
        (user_id,),
    )
    return int(row["n"]) if row else 0


async def mark_read(
    db: Database, *, user_id: int, ids: list[int] | None, now: datetime
) -> int:
    """标记已读。`ids=None` 表示全部已读。返回被改动的条数。"""
    stamp = to_iso(now)
    if ids is None:
        row = await db.fetch_one(
            "SELECT COUNT(*) AS n FROM activity_log WHERE user_id = ? AND read_at IS NULL",
            (user_id,),
        )
        count = int(row["n"]) if row else 0
        if count:
            await db.execute(
                "UPDATE activity_log SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                (stamp, user_id),
            )
        return count

    targets = sorted({int(i) for i in ids})
    if not targets:
        return 0
    placeholders = ",".join("?" * len(targets))
    row = await db.fetch_one(
        f"""
        SELECT COUNT(*) AS n FROM activity_log
         WHERE user_id = ? AND read_at IS NULL AND id IN ({placeholders})
        """,
        (user_id, *targets),
    )
    count = int(row["n"]) if row else 0
    if count:
        await db.execute(
            f"""
            UPDATE activity_log SET read_at = ?
             WHERE user_id = ? AND read_at IS NULL AND id IN ({placeholders})
            """,
            (stamp, user_id, *targets),
        )
    return count


async def clear(db: Database, *, user_id: int) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM activity_log WHERE user_id = ?", (user_id,)
    )
    count = int(row["n"]) if row else 0
    if count:
        await db.execute("DELETE FROM activity_log WHERE user_id = ?", (user_id,))
    return count


__all__ = [
    "DEFAULT_LIMIT",
    "FAILURE_NOTIFY_AT",
    "KIND_CLEANUP",
    "KIND_FEED_FAILURE",
    "KIND_FEED_RECOVERED",
    "LEVELS",
    "LEVEL_ERROR",
    "LEVEL_INFO",
    "LEVEL_WARNING",
    "MAX_KEEP_PER_USER",
    "MAX_LIMIT",
    "Entry",
    "clear",
    "list_entries",
    "mark_read",
    "record",
    "unread_count",
]
