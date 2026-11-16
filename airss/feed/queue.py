"""抓取队列：同源串行、全局并发受限。

为什么要"同源串行"：同一源被并发抓两次会同时写同一批 unique_id，
虽然唯一约束保证不出重复行，但会浪费带宽、并且两次结果的 fetched_at 互相覆盖。
实现方式是一个"在途集合"，同一个 feed_id 已在跑就直接返回 False。
"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 5


class FetchQueue:
    def __init__(self, *, concurrency: int = DEFAULT_CONCURRENCY) -> None:
        self._semaphore = asyncio.Semaphore(concurrency)
        self._in_flight: set[int] = set()
        self._lock = asyncio.Lock()
        self._concurrency = concurrency

    @property
    def concurrency(self) -> int:
        return self._concurrency

    @property
    def in_flight(self) -> frozenset[int]:
        return frozenset(self._in_flight)

    async def acquire(self, feed_id: int) -> bool:
        """登记在途。返回 False 表示该源已在抓取，调用方应直接跳过。

        登记与检查在同一把锁里完成，避免"检查到不在途 → 别人也开始跑"的竞态。
        """
        async with self._lock:
            if feed_id in self._in_flight:
                return False
            self._in_flight.add(feed_id)
        await self._semaphore.acquire()
        return True

    async def release(self, feed_id: int) -> None:
        try:
            self._semaphore.release()
        finally:
            async with self._lock:
                self._in_flight.discard(feed_id)

    async def run(self, feed_id: int, coro_factory) -> bool:
        """便捷封装：拿到槽位才执行，结束时无论成败都释放。

        返回 False 表示被跳过（同源已在抓取）。
        """
        if not await self.acquire(feed_id):
            log.debug("源 %s 已在抓取中，跳过", feed_id)
            return False
        try:
            await coro_factory()
        finally:
            await self.release(feed_id)
        return True
