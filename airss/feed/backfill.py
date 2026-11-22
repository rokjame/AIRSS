"""入库后的正文补抓。

为什么需要它：很多源只给摘要（甚至一条正文都没有），全文要等用户点开才抓。
用户点开时才抓意味着每次第一次读新文章都要等一次外网往返——实测 0.7~1.5 秒，
而读库内已有正文只要 5 毫秒。所以这里在后台提前补齐，用户点开时正文已经在库里。

三条约束，缺一条就会变成麻烦：

- **必须留失败记录**（`save_content_error`）。不留的话下一轮又挑到同一篇，
  站不起来的站点会被反复请求，形成重试风暴。
- **必须限量**。这是后台行为，不能把带宽、目标站和写锁占满：每轮最多
  `BATCH` 篇，同时最多 `CONCURRENCY` 个连接。
- **必须只挑真缺的**。源已经给了全文（`source='feed'`）的不碰；失败过的
  （`error` 非空）不碰；没有链接的（部分脚本源）抓不到，不碰。

跟 `search.pipeline` 一样是「查缺口」式而不是队列表：进程重启、任务中断都
不需要恢复逻辑，最多是同一篇被算两次（`needs_full_text` 与失败记录会挡住重复花费）。
"""

from __future__ import annotations

import asyncio
import logging

from airss.feed import content as feed_content
from airss.store import settings_schema
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

# 一轮最多补这么多篇。调度器每 30 秒巡检一次，等于每分钟最多 20 篇；
# 首次订阅一个大源时慢慢消化，不占满带宽，也不会长时间握着写锁。
BATCH = 10

# 同时出站的连接数。与刷新订阅源用的是两套独立的并发控制：
# 补抓属于后台行为，不该挤掉「刷新订阅源」这条用户能感知到的路径。
CONCURRENCY = 3

_PENDING_SQL = """
    SELECT a.id
      FROM articles a
      LEFT JOIN article_contents c ON c.article_id = a.id
     WHERE a.url IS NOT NULL AND a.url <> ''
       AND (
            c.article_id IS NULL
            OR (c.source = 'excerpt' AND c.error IS NULL)
       )
     ORDER BY a.published_at DESC, a.id DESC
     LIMIT ?
"""


async def pending_article_ids(db: Database, *, limit: int) -> list[int]:
    """按发布时间从新到旧列出还缺正文的文章。

    只读接口没有正文的文章有两种：一条 `article_contents` 都没有，或者只有
    订阅源给的摘要（`excerpt`）。后者补抓成功后会被改写成 `fetch`。
    """
    rows = await db.fetch_all(_PENDING_SQL, (limit,))
    return [int(row["id"]) for row in rows]


class Backfill:
    """按缺口补抓正文。

    `run_once` 自带互斥：上一轮没跑完时直接返回，避免巡检与新文章入库
    同时触发时同一批文章被两条协程各抓一次。
    """

    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        batch: int = BATCH,
        concurrency: int = CONCURRENCY,
    ) -> None:
        self.db = db
        self.clock = clock
        self.batch = batch
        self._semaphore = asyncio.Semaphore(concurrency)
        self._lock = asyncio.Lock()

    async def run_once(self) -> int:
        """补一批，返回成功补到的篇数。"""
        if self._lock.locked():
            return 0

        async with self._lock:
            if not await settings_schema.read_one(
                self.db, settings_schema.FULLTEXT_BACKFILL.key
            ):
                return 0
            ids = await pending_article_ids(self.db, limit=self.batch)
            if not ids:
                return 0
            results = await asyncio.gather(*(self._fetch(article_id) for article_id in ids))
            filled = sum(1 for ok in results if ok)
            if filled:
                log.info("后台补抓正文 %d/%d 篇", filled, len(ids))
            return filled

    async def _fetch(self, article_id: int) -> bool:
        async with self._semaphore:
            try:
                stored = await feed_content.fetch_full_content(
                    self.db, article_id, now=self.clock
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 单篇异常不能让整轮补抓停在这里
                # 留一条失败记录，否则这篇每轮都会被重新挑中，挡住后面的文章
                log.exception("补抓正文出现异常 article=%s", article_id)
                await feed_content.save_content_error(
                    self.db, article_id, error="补抓过程出现异常", now=self.clock
                )
                return False
            return bool(stored and stored.get("html"))


__all__ = ["BATCH", "CONCURRENCY", "Backfill", "pending_article_ids"]
