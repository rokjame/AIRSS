"""跨源事件聚合。

"同一个事件被五个源报道"是 RSS 阅读最大的噪音来源。聚合让列表里只
占一行，展开才看见各方措辞。

不做迭代式聚类（把"与我像的"再和"与它像的"合并）：那样会让
"两篇都跟我像、但它们彼此不像"的文章被串成一组，用户的感受是
"这俩有什么关系"。只做单链接的一步归并，宁可少聚合也不要错聚合。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from airss.search import vectors
from airss.store import settings_schema
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

DEFAULT_THRESHOLD = settings_schema.EVENT_SIMILARITY_THRESHOLD.default
WINDOW_HOURS = 72
MAX_ARTICLES = 2000
MAX_GROUP_SIZE = 12
THRESHOLD_KEY = settings_schema.EVENT_SIMILARITY_THRESHOLD.key
ENABLED_KEY = settings_schema.EVENT_GROUPING_ENABLED.key


@dataclass(frozen=True)
class EventArticle:
    article_id: int
    feed_id: int
    feed_title: str
    title: str
    url: str | None
    published_at: datetime


@dataclass(frozen=True)
class EventGroup:
    """一组报道同一事件的文章。按发布时间升序，第一条最早。"""

    articles: list[EventArticle]
    score: float


def _load_window_sync(
    conn: sqlite3.Connection, user_id: int, model: str, since_iso: str
) -> tuple[list[EventArticle], np.ndarray]:
    rows = conn.execute(
        """
        SELECT a.id, a.feed_id, a.title, a.url, a.published_at,
               COALESCE(s.custom_title, f.title) AS feed_title,
               v.embedding, v.dim
        FROM article_vectors v
        JOIN articles a ON a.id = v.article_id
        JOIN feeds f ON f.id = a.feed_id
        JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE v.embedding_model = ?
          AND a.published_at >= ?
          AND (f.visibility = 'public' OR f.owner_id = ?)
          AND COALESCE((SELECT st.is_hidden FROM user_article_state st
                        WHERE st.user_id = ? AND st.article_id = a.id), 0) = 0
        ORDER BY a.published_at DESC
        LIMIT ?
        """,
        (user_id, model, since_iso, user_id, user_id, MAX_ARTICLES),
    ).fetchall()

    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)

    dim = int(rows[0]["dim"])
    articles: list[EventArticle] = []
    kept: list[np.ndarray] = []
    for row in rows:
        if int(row["dim"]) != dim:
            continue
        articles.append(
            EventArticle(
                article_id=int(row["id"]),
                feed_id=int(row["feed_id"]),
                feed_title=str(row["feed_title"] or ""),
                title=str(row["title"] or ""),
                url=str(row["url"]) if row["url"] else None,
                published_at=datetime.fromisoformat(str(row["published_at"]).replace("Z", "+00:00")),
            )
        )
        kept.append(vectors.from_blob(bytes(row["embedding"]), dim))

    if not kept:
        return [], np.zeros((0, 0), dtype=np.float32)
    return articles, np.vstack(kept)


def _cluster(
    articles: list[EventArticle], matrix: np.ndarray, *, threshold: float
) -> list[EventGroup]:
    if len(articles) < 2:
        return []

    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms <= 1e-12] = 1.0
    unit = matrix / norms
    # 全对全相似度。上限 2000 篇时是 16MB 的 float32，可以接受；
    # 循环算会慢两个数量级。
    sims = unit @ unit.T

    used = np.zeros(len(articles), dtype=bool)
    groups: list[EventGroup] = []

    for index in range(len(articles)):
        if used[index]:
            continue
        similar = [int(i) for i in np.where(sims[index] >= threshold)[0]]
        similar = [i for i in similar if not used[i]]
        if len(similar) < 2:
            continue

        # 同一源的多篇高相似文章不算"事件"——那通常是该源自己的系列报道。
        # 每个源在一个聚合项里只贡献一条（保留最接近的那篇）：两条来自
        # 同一家的同题报道对"看看别人怎么说"没有任何增量。
        by_feed: dict[int, int] = {}
        for i in sorted(similar, key=lambda i: -float(sims[index][i])):
            by_feed.setdefault(articles[i].feed_id, i)
        # 被折叠掉的同源重复项也要标记已用，否则它们会在下一轮
        # 自己又组出一个"事件"，列表里出现两条讲同一件事的聚合
        for i in similar:
            used[i] = True
        if len(by_feed) < 2:
            continue

        member_indices = sorted(by_feed.values(), key=lambda i: articles[i].published_at)
        member_indices = member_indices[:MAX_GROUP_SIZE]

        group_articles = [articles[i] for i in member_indices]
        # 以种子为参照：整组与它的最低相似度，用来给前端展示"这条聚合有多确定"
        lowest = min(float(sims[index][i]) for i in member_indices)
        groups.append(EventGroup(articles=group_articles, score=lowest))

    # 报道方多的排前面，同样多则新的在前
    groups.sort(key=lambda g: (-len(g.articles), -g.articles[0].published_at.timestamp()))
    return groups


async def group_events(
    db: Database,
    *,
    user_id: int,
    model: str,
    now: datetime,
    threshold: float = DEFAULT_THRESHOLD,
    window_hours: int = WINDOW_HOURS,
) -> list[EventGroup]:
    """把时间窗口内的高相似文章归组。

    `threshold <= 0` 表示关闭聚合，直接返回空——比让调用方判断
    "关了就别调"少一处遗漏。
    """
    if threshold <= 0:
        return []

    since = now - timedelta(hours=window_hours)
    articles, matrix = await db.run_read_conn(
        _load_window_sync, user_id, model, to_iso(since)
    )
    if not articles:
        return []
    return _cluster(articles, matrix, threshold=min(max(threshold, 0.01), 1.0))


async def read_settings(db: Database) -> tuple[bool, float]:
    """读聚合开关与阈值。缺省开启，阈值 0.80。"""
    rows = await db.fetch_all(
        "SELECT key, value FROM settings WHERE key IN (?, ?)",
        (ENABLED_KEY, THRESHOLD_KEY),
    )
    values = {str(row["key"]): str(row["value"]) for row in rows}
    enabled = bool(settings_schema.EVENT_GROUPING_ENABLED.coerce(values.get(ENABLED_KEY)))
    threshold = float(
        settings_schema.EVENT_SIMILARITY_THRESHOLD.coerce(values.get(THRESHOLD_KEY))
    )
    return enabled, threshold


__all__ = [
    "DEFAULT_THRESHOLD",
    "ENABLED_KEY",
    "MAX_ARTICLES",
    "THRESHOLD_KEY",
    "WINDOW_HOURS",
    "EventArticle",
    "EventGroup",
    "group_events",
    "read_settings",
]
