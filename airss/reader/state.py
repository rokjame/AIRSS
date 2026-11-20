"""阅读状态：已读、收藏、稍后读、隐藏。

核心决定是**懒创建**：状态行不存在就等于"未读、未收藏、未稍后读、未隐藏"。
预铺的代价很直观：100 个源 × 每天 30 篇 × 10 个用户 = 每天 3 万行、
每月 90 万行，而其中绝大多数永远不会被读。懒创建后，一个月大约只有
实际发生过的操作次数，量级小两个数量级。

代价是查询必须用 LEFT JOIN 并把 NULL 当 false。这个代价只在一个地方付
（文章列表查询），而且有索引可用，比维护 90 万行便宜。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass

from airss.store.db import Database

log = logging.getLogger(__name__)

STATE_COLUMNS = ("is_read", "is_favorite", "is_read_later", "is_hidden")
FIELD_TO_COLUMN = {
    "is_read": "is_read",
    "is_favorite": "is_favorite",
    "is_read_later": "is_read_later",
    "is_hidden": "is_hidden",
}


@dataclass(frozen=True)
class ArticleState:
    article_id: int
    is_read: bool
    is_favorite: bool
    is_read_later: bool
    is_hidden: bool


def _upsert_state_sync(
    conn: sqlite3.Connection,
    user_id: int,
    article_id: int,
    changes: dict[str, bool],
    now_iso: str,
) -> int:
    """写状态并同步调整未读数。返回未读数变化量（-1、0、+1）。"""
    unknown = set(changes) - set(STATE_COLUMNS)
    if unknown:
        raise ValueError(f"未知的状态字段：{sorted(unknown)}")

    before = conn.execute(
        "SELECT is_read, is_hidden FROM user_article_state WHERE user_id = ? AND article_id = ?",
        (user_id, article_id),
    ).fetchone()
    was_read = bool(before["is_read"]) if before else False
    was_hidden = bool(before["is_hidden"]) if before else False

    columns = list(changes)
    # DO UPDATE 里用 excluded.* 而不是再绑一次参数——占位符数量对不上时
    # sqlite3 只会在运行时抛 ProgrammingError，编译期看不出来
    assignments = ", ".join(f"{col} = excluded.{col}" for col in columns)
    values = [1 if changes[col] else 0 for col in columns]

    conn.execute(
        f"""
        INSERT INTO user_article_state (user_id, article_id, {", ".join(columns)}, updated_at)
        VALUES (?, ?, {", ".join("?" * len(columns))}, ?)
        ON CONFLICT(user_id, article_id) DO UPDATE SET
            {assignments},
            updated_at = excluded.updated_at
        """,
        (user_id, article_id, *values, now_iso),
    )

    now_read = bool(changes.get("is_read", was_read))
    now_hidden = bool(changes.get("is_hidden", was_hidden))
    # 未读的定义是「既没读、也没隐藏」——与 recompute_unread 和规则引擎
    # （`airss/reader/rules.py` 的 `was_unread = not (was_read or was_hidden)`）
    # 保持一致。只盯 is_read 会让「隐藏一篇未读文章」时角标不减，
    # 而每天的 recompute_unread 又会把它修正回去，于是界面上角标忽高忽低。
    was_unread = not (was_read or was_hidden)
    now_unread = not (now_read or now_hidden)
    delta = int(now_unread) - int(was_unread)

    if now_read and not was_read:
        # 只在这里记阅读事件：这条路径是用户主动点出来的。
        # 规则引擎走自己的 _write_states_sync，那里不记——规则把 200 篇
        # 自动标成已读不等于用户读了 200 篇，记进去会让统计彻底失真。
        conn.execute(
            "INSERT INTO reading_events (user_id, article_id, occurred_at) VALUES (?, ?, ?)",
            (user_id, article_id, now_iso),
        )

    if delta:
        # MAX(0, ...) 兜底：计数是去规范化的，任何路径漏减都会让它漂移，
        # 至少别漂成负数让 UI 显示 "-3"。
        conn.execute(
            """
            UPDATE subscriptions
            SET unread_count = MAX(0, unread_count + ?)
            WHERE user_id = ? AND feed_id = (SELECT feed_id FROM articles WHERE id = ?)
            """,
            (delta, user_id, article_id),
        )

    return delta


async def set_state(
    db: Database,
    *,
    user_id: int,
    article_id: int,
    now_iso: str,
    **changes: bool,
) -> int:
    """修改一篇文章的状态字段。返回未读数变化量。"""
    if not changes:
        return 0
    return int(
        await db.run_write(_upsert_state_sync, user_id, article_id, changes, now_iso)
    )


async def mark_read(
    db: Database, *, user_id: int, article_id: int, now_iso: str, read: bool = True
) -> int:
    return await set_state(
        db, user_id=user_id, article_id=article_id, now_iso=now_iso, is_read=read
    )


async def get_state(db: Database, user_id: int, article_id: int) -> ArticleState:
    row = await db.fetch_one(
        "SELECT is_read, is_favorite, is_read_later, is_hidden "
        "FROM user_article_state WHERE user_id = ? AND article_id = ?",
        (user_id, article_id),
    )
    if row is None:
        return ArticleState(article_id, False, False, False, False)
    return ArticleState(
        article_id=article_id,
        is_read=bool(row["is_read"]),
        is_favorite=bool(row["is_favorite"]),
        is_read_later=bool(row["is_read_later"]),
        is_hidden=bool(row["is_hidden"]),
    )


def _mark_all_read_sync(
    conn: sqlite3.Connection,
    user_id: int,
    feed_ids: list[int],
    now_iso: str,
    bound: tuple[str, int, str] | None = None,
) -> int:
    """把范围内所有未读标记为已读。返回影响行数。

    用 INSERT ... SELECT ... ON CONFLICT 一次完成，避免先查文章 id 再逐条更新——
    几千篇文章的源逐条 UPDATE 会把写锁持有很久。

    ``bound`` 是 ``(published_at, article_id, direction)``，用于"以某篇为界批量标读"。
    direction 取 ``before`` 表示这篇及列表下方（更早），``after`` 表示这篇及上方（更新）。
    用行值比较取闭区间，因此界面上的"这一条"本身也会被标读——用户右键点在一篇
    未读文章上说"以下全读"时，他显然没打算把自己点的那篇落下。
    """
    if not feed_ids:
        return 0
    placeholders = ",".join("?" * len(feed_ids))
    bound_clause = ""
    bound_params: list[object] = []
    if bound is not None:
        bound_at, bound_id, direction = bound
        # 行值比较而不是 (published_at < ? OR (published_at = ? AND id < ?))：
        # 后者在 SQLite 上常退化成全表扫，前者能走 idx_articles_feed_published。
        operator = "<=" if direction == "before" else ">="
        bound_clause = f" AND (a.published_at, a.id) {operator} (?, ?)"
        bound_params = [bound_at, bound_id]

    rows = conn.execute(
        f"""
        SELECT a.id AS id, a.feed_id AS feed_id FROM articles a
        WHERE a.feed_id IN ({placeholders})
          AND NOT EXISTS (
            SELECT 1 FROM user_article_state s
            WHERE s.user_id = ? AND s.article_id = a.id
              AND (s.is_read = 1 OR s.is_hidden = 1)
          ){bound_clause}
        """,
        (*feed_ids, user_id, *bound_params),
    ).fetchall()

    if not rows:
        return 0

    conn.executemany(
        """
        INSERT INTO user_article_state (user_id, article_id, is_read, updated_at)
        VALUES (?, ?, 1, ?)
        ON CONFLICT(user_id, article_id) DO UPDATE SET
            is_read = 1,
            updated_at = excluded.updated_at
        """,
        [(user_id, int(row["id"]), now_iso) for row in rows],
    )

    per_feed: dict[int, int] = {}
    for row in rows:
        per_feed[int(row["feed_id"])] = per_feed.get(int(row["feed_id"]), 0) + 1
    conn.executemany(
        "UPDATE subscriptions SET unread_count = MAX(0, unread_count - ?) "
        "WHERE user_id = ? AND feed_id = ?",
        [(count, user_id, feed_id) for feed_id, count in per_feed.items()],
    )

    # 这里**不**记阅读事件。"全部已读"是清空收件箱，不是读过了：
    # 一次给 500 篇标记已读会让统计显示"本月读了 500 篇"，
    # 那么这份统计和据此生成的阅读报告就一起废了。
    return len(rows)


async def mark_all_read(
    db: Database,
    *,
    user_id: int,
    feed_ids: list[int],
    now_iso: str,
    bound: tuple[str, int, str] | None = None,
) -> int:
    return int(await db.run_write(_mark_all_read_sync, user_id, feed_ids, now_iso, bound))


def _recompute_unread_sync(conn: sqlite3.Connection, user_id: int) -> list[tuple[int, int, int]]:
    """按真实文章数重算未读，返回 (feed_id, 旧值, 新值) 列表。

    每天跑一次。去规范化的计数不可能永远准确（进程崩溃可能丢掉一次 UPDATE），
    与其让用户看到错误的角标，不如低价地定期对齐。
    """
    rows = conn.execute(
        """
        SELECT s.feed_id AS feed_id, s.unread_count AS old_count,
               (
                 SELECT COUNT(*) FROM articles a
                 WHERE a.feed_id = s.feed_id
                   AND NOT EXISTS (
                     SELECT 1 FROM user_article_state st
                     WHERE st.user_id = s.user_id AND st.article_id = a.id AND st.is_read = 1
                   )
                   AND NOT EXISTS (
                     SELECT 1 FROM user_article_state st
                     WHERE st.user_id = s.user_id AND st.article_id = a.id AND st.is_hidden = 1
                   )
               ) AS new_count
        FROM subscriptions s WHERE s.user_id = ?
        """,
        (user_id,),
    ).fetchall()

    fixes: list[tuple[int, int, int]] = []
    for row in rows:
        old = int(row["old_count"])
        new = int(row["new_count"])
        if old != new:
            fixes.append((int(row["feed_id"]), old, new))

    for feed_id, _, new in fixes:
        conn.execute(
            "UPDATE subscriptions SET unread_count = ? WHERE user_id = ? AND feed_id = ?",
            (new, user_id, feed_id),
        )
    return fixes


async def recompute_unread(db: Database, user_id: int) -> list[tuple[int, int, int]]:
    return list(await db.run_write(_recompute_unread_sync, user_id))


async def unread_total(db: Database, user_id: int) -> int:
    row = await db.fetch_one(
        "SELECT COALESCE(SUM(unread_count), 0) AS n FROM subscriptions WHERE user_id = ?",
        (user_id,),
    )
    return int(row["n"]) if row else 0
