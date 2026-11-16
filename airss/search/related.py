"""主题时间线：把围绕同一主题的报道按时间串起来。

与"相关文章"的区别在于**去重与连续性**：相关文章可能十篇都在讲同一
个事件的同一天，读起来是重复；时间线要的是"这个话题怎么演变的"，
所以同一天只留一篇（保留与当前文章最接近的那篇）。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from airss.search import vectors
from airss.store.db import Database


@dataclass(frozen=True)
class TimelineItem:
    article_id: int
    title: str
    feed_title: str
    published_at: datetime
    score: float


def _fetch_meta_sync(
    conn: sqlite3.Connection, user_id: int, article_ids: list[int]
) -> dict[int, tuple[str, str, datetime]]:
    if not article_ids:
        return {}
    placeholders = ",".join("?" * len(article_ids))
    rows = conn.execute(
        f"""
        SELECT a.id, a.title, a.published_at,
               COALESCE(s.custom_title, f.title) AS feed_title
        FROM articles a
        JOIN feeds f ON f.id = a.feed_id
        LEFT JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE a.id IN ({placeholders})
        """,
        (user_id, *article_ids),
    ).fetchall()
    result: dict[int, tuple[str, str, datetime]] = {}
    for row in rows:
        raw = str(row["published_at"]).replace("Z", "+00:00")
        result[int(row["id"])] = (
            str(row["title"] or ""),
            str(row["feed_title"] or ""),
            datetime.fromisoformat(raw),
        )
    return result


async def timeline_for(
    db: Database,
    *,
    user_id: int,
    article_id: int,
    months: int = 12,
    limit: int = 20,
    min_similarity: float = 0.45,
) -> list[TimelineItem]:
    """以某篇为锚点，返回同主题的历史文章（含锚点本身），按时间升序。

    不按发布时间窗口过滤：长期关联的价值恰在"半年前也聊过这事"。
    但用 `limit` 与相似度两条限制防止它变成"把整个库按时间排一遍"。
    """
    anchor = await vectors.get_vector(db, article_id)
    if anchor is None:
        return []

    hits = await vectors.search(
        db,
        user_id=user_id,
        query_embedding=anchor.embedding.tolist(),
        model=anchor.model,
        limit=max(limit * 3, 30),
        min_similarity=min_similarity,
    )
    if not hits and article_id not in {hit.article_id for hit in hits}:
        hits = [vectors.Hit(article_id=article_id, score=1.0)]
    elif article_id not in {hit.article_id for hit in hits}:
        hits.append(vectors.Hit(article_id=article_id, score=1.0))

    meta = await db.run_read_conn(
        _fetch_meta_sync, user_id, [hit.article_id for hit in hits]
    )

    # 同一天只留分数最高的一篇：一天之内五篇同题报道对时间线没有增量
    by_day: dict[tuple[int, int, int], TimelineItem] = {}
    for hit in hits:
        info = meta.get(hit.article_id)
        if info is None:
            continue
        title, feed_title, published_at = info
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)
        key = (published_at.year, published_at.month, published_at.day)
        item = TimelineItem(
            article_id=hit.article_id,
            title=title,
            feed_title=feed_title,
            published_at=published_at,
            score=hit.score,
        )
        existing = by_day.get(key)
        if existing is None or item.score > existing.score:
            by_day[key] = item

    items = sorted(by_day.values(), key=lambda i: i.published_at)

    # 只保留最近 N 个月，避免把两三年前的古早文章也拉进来。
    # 用 30 天/月近似——这里只是"不要太久远"的软约束，不是计费口径。
    if items:
        cutoff = items[-1].published_at - timedelta(days=30 * months)
        items = [i for i in items if i.published_at >= cutoff]

    return items[-limit:]


__all__ = ["TimelineItem", "timeline_for"]
