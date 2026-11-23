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

# 层级上限。前端拖拽时也会拦，但接口不能只依赖前端。
MAX_CATEGORY_DEPTH = 5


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


def _rename_prefix_sync(
    conn: sqlite3.Connection, user_id: int, old: str, new: str
) -> int:
    # 同时改自身与所有子分类：前缀必须连同分隔符一起替换，
    # 否则「技术」改名成「科技」之后「技术评论/AI」也会被顺手改掉。
    like_self = old
    like_child = old + "/%"
    rows = conn.execute(
        "SELECT feed_id, category FROM subscriptions "
        "WHERE user_id = ? AND (category = ? OR category LIKE ?)",
        (user_id, like_self, like_child),
    ).fetchall()
    if not rows:
        return 0
    for row in rows:
        current = str(row["category"])
        renamed = new + current[len(old):] if len(current) > len(old) else new
        conn.execute(
            "UPDATE subscriptions SET category = ? WHERE user_id = ? AND feed_id = ?",
            (renamed, user_id, int(row["feed_id"])),
        )
    return len(rows)


async def rename_category(
    db: Database, *, user_id: int, path: str, new_name: str
) -> int:
    """给分类的最后一段改名，子分类跟着改。返回受影响的订阅数。

    分类只是订阅行上的字符串，没有独立的分类表——改名就是把这些行
    的路径前缀换掉。这样不会留下"空分类"这种需要额外清理的中间态。
    """
    old = normalize_category(path)
    if not old:
        raise ValueError("根分类不能改名")
    name = (new_name or "").strip()
    if not name:
        raise ValueError("分类名不能为空")
    if "/" in name:
        raise ValueError("分类名不能包含斜杠")

    parts = old.split("/")
    renamed = "/".join([*parts[:-1], name])
    renamed = normalize_category(renamed)
    if renamed == old:
        return 0
    return await db.run_write(_rename_prefix_sync, user_id, old, renamed)


def _delete_category_sync(conn: sqlite3.Connection, user_id: int, path: str) -> int:
    """删掉这一层，子孙分类各上提一级。"""
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    rows = conn.execute(
        "SELECT feed_id, category FROM subscriptions "
        "WHERE user_id = ? AND (category = ? OR category LIKE ?)",
        (user_id, path, path + "/%"),
    ).fetchall()
    for row in rows:
        current = str(row["category"])
        if current == path:
            target = parent
        else:
            tail = current[len(path) + 1:]
            target = f"{parent}/{tail}" if parent else tail
        conn.execute(
            "UPDATE subscriptions SET category = ? WHERE user_id = ? AND feed_id = ?",
            (target, user_id, int(row["feed_id"])),
        )
    return len(rows)


async def delete_category(db: Database, *, user_id: int, path: str) -> int:
    """删掉这一层分类，源不会被退订。

    直接挂在它下面的源上提到父分类；子分类整体上提一级，
    例如删「技术」时「技术/AI」变成「AI」。删掉源才是破坏性操作，
    这里只调整归类，用户不必担心点一下就丢订阅。
    """
    old = normalize_category(path)
    if not old:
        raise ValueError("根分类不能删除")
    return await db.run_write(_delete_category_sync, user_id, old)


def _apply_layout_sync(
    conn: sqlite3.Connection, user_id: int, items: list[tuple[int, str, int]]
) -> int:
    """一次写入一批「源 → (分类, 顺序)」。

    拖拽一次可能同时改变归类与顺序（拖到别的分类里就是改归类）。分两次
    请求写会留下「已换分类但还没排序」的中间态，界面上表现为源跳到列表
    末尾再弹回来，所以放在同一个事务里。

    只改传进来的行，不动其他人、也不动本人在别处的行——拖拽时前端只送
    受影响的那些源。
    """
    if not items:
        return 0
    owned = {
        int(row["feed_id"])
        for row in conn.execute(
            "SELECT feed_id FROM subscriptions WHERE user_id = ?", (user_id,)
        ).fetchall()
    }
    missing = [feed_id for feed_id, _, _ in items if feed_id not in owned]
    if missing:
        raise ValueError(f"未订阅的源：{missing[0]}")

    for feed_id, category, position in items:
        conn.execute(
            "UPDATE subscriptions SET category = ?, position = ? "
            "WHERE user_id = ? AND feed_id = ?",
            (category, position, user_id, feed_id),
        )
    return len(items)


async def apply_layout(
    db: Database, *, user_id: int, items: list[tuple[int, str, int]]
) -> int:
    """批量设置分类与顺序。item 是 (feed_id, category, position)。

    分类会先规范化、再校验层级：拖拽能产生任意深的路径（拖进一个孙分类的
    子级），5 级上限必须在这里守住，否则前端显示正常、库里却存了第 6 级。
    """
    cleaned: list[tuple[int, str, int]] = []
    for feed_id, category, position in items:
        normalized = normalize_category(category)
        if len(normalized.split("/")) > MAX_CATEGORY_DEPTH:
            raise ValueError(f"分类层级最多 {MAX_CATEGORY_DEPTH} 级")
        cleaned.append((feed_id, normalized, max(0, position)))
    return await db.run_write(_apply_layout_sync, user_id, cleaned)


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
