"""收藏与知识库的联动。

收藏即入库是**自动**的，但它的来源标记是 `favorite` 而不是 `explicit`，
所以取消收藏时要一起删掉——这是"收藏"这个动作的含义决定的：
用户收起收藏等于说"这篇不用留了"。

显式加入过的条目在收藏后仍是 `explicit`，取消收藏不会动它。
"""

from __future__ import annotations

import logging
from datetime import datetime

from airss.kb import store as kb_store
from airss.store.db import Database

log = logging.getLogger(__name__)


async def article_title(db: Database, article_id: int) -> str:
    row = await db.fetch_one("SELECT title FROM articles WHERE id = ?", (article_id,))
    if row is None:
        return ""
    return str(row["title"] or "").strip()


async def sync_favorite(
    db: Database, *, user_id: int, article_id: int, is_favorite: bool, now: datetime
) -> None:
    """收藏/取消收藏时同步知识库。失败只记日志，不影响状态变更本身。"""
    try:
        if is_favorite:
            title = await article_title(db, article_id)
            if not title:
                return
            await kb_store.add_article(
                db,
                user_id=user_id,
                article_id=article_id,
                title=title,
                reason=kb_store.REASON_FAVORITE,
                now=now,
            )
        else:
            await kb_store.drop_favorite_documents(
                db, user_id=user_id, article_ids=[article_id]
            )
    except kb_store.KbError as exc:
        # 容量满了不该让"收藏"这个动作失败——收藏是阅读功能，不是知识库功能
        log.info("收藏未写入知识库（%s）：%s", article_id, exc)
    except Exception:  # noqa: BLE001
        log.exception("同步收藏到知识库失败：article=%s", article_id)


__all__ = ["article_title", "sync_favorite"]
