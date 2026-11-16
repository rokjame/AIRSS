"""订阅：把源与用户关联起来，承载"每个用户自己的分类与顺序"。

分类和排序存在 subscriptions 而不是 feeds 上，因为同一个公共源被两个用户订阅时，
A 想归到"技术"、B 想归到"稍后看"，这两件事互不相干。把它们放在 feeds 上
就只能有一个答案，第二个用户订阅时会把第一个人的分类改掉。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 分类用 "A/B" 的路径写法表示层级。'' 表示"未分类"。
MAX_CATEGORY_LENGTH = 200


@dataclass(frozen=True)
class Subscription:
    user_id: int
    feed_id: int
    category: str
    position: int
    custom_title: str | None
    unread_count: int
    created_at: str
    # '' = 跟随全局设置；'rendered' / 'webpage' = 该源自己的选择
    view_mode: str = ""


# 打开方式的合法取值。空串表示"跟随全局"，也是唯一表示"未设置"的值。
VIEW_MODES = frozenset({"", "rendered", "webpage"})
VIEW_MODE_GLOBAL = ""
VIEW_MODE_RENDERED = "rendered"
VIEW_MODE_WEBPAGE = "webpage"


def _row_to_subscription(row: sqlite3.Row) -> Subscription:
    return Subscription(
        user_id=row["user_id"],
        feed_id=row["feed_id"],
        category=row["category"],
        position=row["position"],
        custom_title=row["custom_title"],
        unread_count=row["unread_count"],
        created_at=row["created_at"],
        view_mode=str(row["view_mode"] or ""),
    )


def normalize_category(raw: str | None) -> str:
    """把用户输入的分类整理成规范路径。

    - 去掉首尾与各段内的空白：" 技术 / Python " → "技术/Python"
    - 去掉空段："技术//Python" → "技术/Python"
    - 去掉首尾斜杠
    """
    if not raw:
        return ""
    parts = [part.strip() for part in raw.split("/")]
    cleaned = "/".join(part for part in parts if part)
    if len(cleaned) > MAX_CATEGORY_LENGTH:
        raise ValueError(f"分类名过长（上限 {MAX_CATEGORY_LENGTH} 字符）")
    return cleaned


def _subscribe_sync(
    conn: sqlite3.Connection, user_id: int, feed_id: int, category: str, now_iso: str
) -> None:
    """插入订阅。已存在则什么都不做——重复订阅必须幂等。"""
    row = conn.execute(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    ).fetchone()
    if row is not None:
        return

    count_row = conn.execute(
        "SELECT COUNT(*) AS n FROM articles WHERE feed_id = ?", (feed_id,)
    ).fetchone()
    initial_unread = int(count_row["n"]) if count_row else 0

    # 新订阅排在最后
    pos_row = conn.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM subscriptions WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    position = int(pos_row["p"]) if pos_row else 0

    conn.execute(
        """
        INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, feed_id, category, position, initial_unread, now_iso),
    )


async def subscribe(
    db: Database,
    *,
    user_id: int,
    feed_id: int,
    category: str = "",
    now: datetime,
) -> Subscription:
    """订阅一个源。重复订阅不报错，且不改变已有分类。

    初始未读数取该源已有的文章数：用户刚订阅时看到"这个源有多少篇没读"
    应该是全部文章，而不是从此刻之后的新文章。
    """
    normalized = normalize_category(category)
    await db.run_write(_subscribe_sync, user_id, feed_id, normalized, to_iso(now))

    row = await db.fetch_one(
        "SELECT * FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        raise RuntimeError("订阅写入后无法读回")
    return _row_to_subscription(row)


async def unsubscribe(db: Database, *, user_id: int, feed_id: int) -> bool:
    """取消订阅。只影响本人；源本身与文章不受影响。"""
    row = await db.fetch_one(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        return False
    await db.execute(
        "DELETE FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    return True


async def get_subscription(db: Database, user_id: int, feed_id: int) -> Subscription | None:
    row = await db.fetch_one(
        "SELECT * FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    return _row_to_subscription(row) if row else None


async def list_subscriptions(db: Database, user_id: int) -> list[Subscription]:
    rows = await db.fetch_all(
        "SELECT * FROM subscriptions WHERE user_id = ? ORDER BY category, position, feed_id",
        (user_id,),
    )
    return [_row_to_subscription(row) for row in rows]


async def set_category(
    db: Database, *, user_id: int, feed_id: int, category: str
) -> bool:
    """改分类。只动这一行，别的用户对同一源的分类不受影响。"""
    normalized = normalize_category(category)
    row = await db.fetch_one(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        return False
    await db.execute(
        "UPDATE subscriptions SET category = ? WHERE user_id = ? AND feed_id = ?",
        (normalized, user_id, feed_id),
    )
    return True


async def set_position(db: Database, *, user_id: int, feed_id: int, position: int) -> bool:
    row = await db.fetch_one(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        return False
    await db.execute(
        "UPDATE subscriptions SET position = ? WHERE user_id = ? AND feed_id = ?",
        (position, user_id, feed_id),
    )
    return True


async def set_custom_title(
    db: Database, *, user_id: int, feed_id: int, custom_title: str | None
) -> bool:
    row = await db.fetch_one(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        return False
    await db.execute(
        "UPDATE subscriptions SET custom_title = ? WHERE user_id = ? AND feed_id = ?",
        ((custom_title or "").strip() or None, user_id, feed_id),
    )
    return True


async def set_view_mode(
    db: Database, *, user_id: int, feed_id: int, view_mode: str
) -> bool:
    """设置该源的打开方式。传空串表示恢复成"跟随全局"。"""
    if view_mode not in VIEW_MODES:
        raise ValueError(f"不支持的打开方式：{view_mode}")
    row = await db.fetch_one(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND feed_id = ?", (user_id, feed_id)
    )
    if row is None:
        return False
    await db.execute(
        "UPDATE subscriptions SET view_mode = ? WHERE user_id = ? AND feed_id = ?",
        (view_mode, user_id, feed_id),
    )
    return True


async def list_categories(db: Database, user_id: int) -> list[str]:
    """列出该用户用到的分类路径（去重、排序）。"""
    rows = await db.fetch_all(
        "SELECT DISTINCT category FROM subscriptions WHERE user_id = ? AND category <> '' "
        "ORDER BY category",
        (user_id,),
    )
    return [str(row["category"]) for row in rows]


# 分类前缀匹配。用 substr 精确比对"前缀 + 分隔符"，而不是 LIKE：
# LIKE '技术%' 会把"技术评论"也匹配进来，而用户显然认为是两个分类。
# 同时要匹配分类本身（"技术"）与子分类（"技术/Python"）。
CATEGORY_PREFIX_SQL = "(s.category = ? OR substr(s.category, 1, length(?) + 1) = ? || '/')"


def category_prefix_params(category: str) -> tuple[str, str, str]:
    return (category, category, category)


async def feeds_in_category(db: Database, user_id: int, category: str) -> list[int]:
    """取某分类下（含子分类）的源 id。"""
    normalized = normalize_category(category)
    if not normalized:
        rows = await db.fetch_all(
            "SELECT feed_id FROM subscriptions WHERE user_id = ? AND category = ''",
            (user_id,),
        )
    else:
        rows = await db.fetch_all(
            f"""
            SELECT s.feed_id FROM subscriptions s
            WHERE s.user_id = ? AND {CATEGORY_PREFIX_SQL}
            """,
            (user_id, *category_prefix_params(normalized)),
        )
    return [int(row["feed_id"]) for row in rows]
