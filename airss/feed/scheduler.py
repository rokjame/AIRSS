"""定时抓取循环。

**为什么不用 APScheduler**：需要的只有"每 30 秒看一眼哪些源到期"。
APScheduler 会为每个源建一个 job、维护自己的内存状态，还得处理进程重启
后内存与库里 `next_refresh_at` 的对应关系。一个 while 循环加一次
`feeds_due_for_refresh` 查询，语义更清楚，重启后也不需要任何恢复动作。

**为什么到期时间存库而不是存内存**：容器随时被重启。如果到期时间只在
内存里，重启后所有源都从"现在"开始算，重启频繁的实例会永远抓不到东西。
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from airss.feed import cleanup as feed_cleanup
from airss.feed import media as feed_media
from airss.feed import refresh as feed_refresh
from airss.feed import store
from airss.feed.queue import FetchQueue
from airss.lifecycle import SHUTDOWN_GRACE_SECONDS, Lifecycle
from airss.store.clock import Clock
from airss.store.db import Database

if TYPE_CHECKING:  # 只为类型标注：运行时不加载 AI 与向量模块
    from airss.search.pipeline import PipelineResult

log = logging.getLogger(__name__)

# 巡检间隔。不是"抓取间隔"——真正决定抓哪一源的是 feeds.next_refresh_at。
TICK_SECONDS = 30.0
BATCH_SIZE = 50

# 清理不必每 30 秒看一眼：保留期以天为单位，一天查一次都嫌勤。
# 一小时一次是为了让"刚点完启用"的用户在一小时内看到效果。
CLEANUP_INTERVAL_SECONDS = 3600.0

# 查询规划器的统计信息一天刷一次就够。数据分布不会在一小时内变到需要重猜；
# 而 PRAGMA optimize 在统计没过期时只是一次极轻的检查，真正的开销只在它
# 决定要 ANALYZE 的那一次。
OPTIMIZE_INTERVAL_SECONDS = 24 * 3600.0


class PostFetchPipeline(Protocol):
    """入库后管线的形状。

    只声明 `run_once`，这样调度器不必 import `search.pipeline`（它会
    反向拉起 AI 与向量模块），测试里也能塞一个只记调用的假对象。
    """

    async def run_once(self) -> "PipelineResult": ...


class ContentBackfill(Protocol):
    """正文补抓的形状。同上：测试里塞假对象，不必碰网络。"""

    async def run_once(self) -> int: ...


class Scheduler:
    """单进程抓取调度。

    每轮只做三件事：取到期源 → 投给并发池 → 睡一会儿。抓取本身
    在 `refresh_feed` 里完成，这里不碰解析与入库。
    """

    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        concurrency: int = 5,
        tick_seconds: float = TICK_SECONDS,
        pipeline: PostFetchPipeline | None = None,
        backfill: ContentBackfill | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self.db = db
        self.clock = clock
        self.queue = FetchQueue(concurrency=concurrency)
        self.tick_seconds = tick_seconds
        # 入库后的 AI 管线（向量/标签/标题译文）。为 None 表示未配置，
        # 抓取照常进行——基础阅读不依赖 AI。
        self.pipeline = pipeline
        # 正文补抓。为 None 表示关闭（设置里关掉后台补全，或测试没给）。
        self.backfill = backfill
        # 图片缓存目录的父目录。为 None 时跳过图片回收（测试里通常不需要）
        self.data_dir = data_dir
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        # 在途抓取：退出时要等它们写完，否则数据库会在写入途中被关掉
        self._fetch_tasks: set[asyncio.Task[None]] = set()
        self._pipeline_task: asyncio.Task[None] | None = None
        self._backfill_task: asyncio.Task[None] | None = None
        # 清理单独一个槽位，不并进 _fetch_tasks：那个集合的语义是"在途抓取"，
        # 外部（含测试与 in_flight 计数）都按这个语义读它。
        self._cleanup_task: asyncio.Task[None] | None = None
        # 上次跑清理的单调时间。0 表示本进程还没跑过，首轮巡检立刻查一次
        # （用户刚开开关时不必等一小时）。
        self._last_cleanup = 0.0
        # 上次刷查询规划器统计的单调时间。同上，首轮立即跑一次：进程刚起来时
        # 数据分布可能已经变过（上次运行期间的抓取），不该再按旧统计跑一天。
        self._last_optimize = 0.0
        self._optimize_task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def in_flight(self) -> int:
        return len(self._fetch_tasks)

    def start(self, lifecycle: Lifecycle | None = None) -> None:
        if self.running:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="airss-scheduler")
        if lifecycle is not None:
            lifecycle.track(self._task)
            lifecycle.register("抓取调度器", self.stop)

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        if task is not None:
            # 只等一小会儿：_loop 正在等 _stop，正常情况下立刻返回
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
            self._task = None
        await self._drain_pipeline()
        await self._drain_backfill()
        await self._drain_cleanup()
        await self._drain_optimize()
        await self._drain_fetches()

    async def _drain_cleanup(self) -> None:
        """等清理结束。

        它也在写库（DELETE + VACUUM），连接关掉后再删就是往已释放的
        句柄上打。VACUUM 可能跑几十秒，所以先等一段再取消。
        """
        task = self._cleanup_task
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=SHUTDOWN_GRACE_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            log.warning("清理未在 %.0fs 内结束，取消", SHUTDOWN_GRACE_SECONDS)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._cleanup_task = None

    async def _drain_optimize(self) -> None:
        """等统计刷新结束。

        它要写 sqlite_stat1，也是数据库写入；连接关掉后再写就是往已释放
        的句柄上打。平时这一步几乎瞬间返回，真在 ANALYZE 时也不会太久。
        """
        task = self._optimize_task
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=SHUTDOWN_GRACE_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            log.warning("统计刷新未在 %.0fs 内结束，取消", SHUTDOWN_GRACE_SECONDS)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._optimize_task = None

    async def _drain_pipeline(self) -> None:
        """等入库管线跑完当前一轮。

        它会写向量与标签，属于数据库写入；数据库关闭前必须结束。
        管线本身分段提交、每轮有上限，所以等一会儿通常就够。
        """
        task = self._pipeline_task
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=SHUTDOWN_GRACE_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._pipeline_task = None

    async def _drain_backfill(self) -> None:
        """等正文补抓结束。

        它同时在写 `article_contents`，属于数据库写入；连接关闭前必须结束。
        一轮只有十来篇，正常几秒就完；等不到就取消，没抓完的下轮自会重来
        （失败记录只写「抓到但失败」，取消不会留脏标记）。
        """
        task = self._backfill_task
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=SHUTDOWN_GRACE_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._backfill_task = None

    async def _drain_fetches(self) -> None:
        """等在途抓取结束。

        顺序上必须先于数据库关闭：抓取结束时还要写 last_success_at、
        unread_count 与变更计数，连接先关会让这批写入丢掉。
        """
        pending = [task for task in self._fetch_tasks if not task.done()]
        if not pending:
            return
        log.info("等待 %d 个在途抓取结束（上限 %.0fs）", len(pending), SHUTDOWN_GRACE_SECONDS)
        _, still = await asyncio.wait(pending, timeout=SHUTDOWN_GRACE_SECONDS)
        if still:
            log.warning("有 %d 个抓取未在 %.0fs 内结束，取消", len(still), SHUTDOWN_GRACE_SECONDS)
            for task in still:
                task.cancel()
            await asyncio.gather(*still, return_exceptions=True)

    async def _loop(self) -> None:
        log.info("抓取调度器已启动，巡检间隔 %.0f 秒", self.tick_seconds)
        while not self._stop.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 一轮出错不该让调度器死掉
                log.exception("调度巡检失败，下轮重试")

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.tick_seconds)
            except asyncio.TimeoutError:
                continue

        log.info("抓取调度器已停止")

    def _kick_pipeline(self) -> None:
        """把入库后的补建工作丢到后台，不阻塞下一轮巡检。

        每轮都试一次而不是"有新文章才跑"：管线自己查缺口，空跑一次的成本
        只有三条 SELECT。反过来，如果只在插入成功后触发，进程重启时正在
        处理的那批文章就永远不会被补上。
        """
        if self.pipeline is None:
            return
        if self._pipeline_task is not None and not self._pipeline_task.done():
            return
        task = asyncio.create_task(self._run_pipeline(), name="airss-pipeline")
        self._pipeline_task = task
        task.add_done_callback(self._clear_pipeline_task)

    def _clear_pipeline_task(self, task: asyncio.Task[None]) -> None:
        if self._pipeline_task is task:
            self._pipeline_task = None

    async def _run_pipeline(self) -> None:
        if self.pipeline is None:  # _kick_pipeline 已判过，这里收窄类型
            return
        try:
            result = await self.pipeline.run_once()
            if result.embedded or result.enriched or result.translated:
                log.info(
                    "入库管线：向量 %d、标签 %d、标题译文 %d",
                    result.embedded,
                    result.enriched,
                    result.translated,
                )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("入库管线失败，下轮重试")

    def _kick_backfill(self) -> None:
        """把正文补抓丢到后台。

        与 AI 管线同样的道理：一次外网抓取要几百毫秒到几秒，写在巡检里
        会把抓取调度整体拖慢。补抓自己查缺口、每轮有上限，重启不需要恢复。
        """
        if self.backfill is None:
            return
        if self._backfill_task is not None and not self._backfill_task.done():
            return
        task = asyncio.create_task(self._run_backfill(), name="airss-backfill")
        self._backfill_task = task
        task.add_done_callback(self._clear_backfill_task)

    def _clear_backfill_task(self, task: asyncio.Task[None]) -> None:
        if self._backfill_task is task:
            self._backfill_task = None

    async def _run_backfill(self) -> None:
        if self.backfill is None:  # _kick_backfill 已判过，这里收窄类型
            return
        try:
            await self.backfill.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("正文补抓失败，下轮重试")

    async def run_once(self) -> int:
        """跑一轮巡检，返回本轮投递的源数。也用作测试入口。"""
        now = self.clock.now()
        due = await store.feeds_due_for_refresh(self.db, now=now, limit=BATCH_SIZE)
        dispatched = 0
        for feed in due:
            # 已经在抓的源跳过：同一个源并发抓两次会重复入库并浪费带宽。
            # 队列内部也会拒绝，这里先判一次省掉建协程的开销。
            if not await self.queue.acquire(feed.id):
                continue
            dispatched += 1
            task = asyncio.create_task(self._fetch(feed.id, now), name=f"fetch-{feed.id}")
            self._fetch_tasks.add(task)
            task.add_done_callback(self._fetch_tasks.discard)

        # 管线不必等这批抓取结束：它自己查缺口，抓完的下一轮自然会看到。
        # 用独立的 task 是为了让巡检间隔不被向量/抽取的耗时拖长——
        # 一次批量 embedding 可能几十秒，写在巡检里会让抓取调度整体变慢。
        self._kick_pipeline()
        self._kick_backfill()
        self._kick_cleanup()
        self._kick_optimize()
        return dispatched

    def _kick_cleanup(self) -> None:
        """按小时节流地跑一次清理。

        放在巡检里而不是建独立定时器：清理与抓取共享同一个写连接，
        在这里发起天然与抓取串行，不会互相抢锁。
        """
        now = time.monotonic()
        if self._last_cleanup and now - self._last_cleanup < CLEANUP_INTERVAL_SECONDS:
            return
        # 上一轮还在跑（VACUUM 在大库上可能超过一小时）时不再起一轮：
        # 两个清理任务会争同一把写锁，而且第二个的 DELETE 看不到第一个的成果。
        if self._cleanup_task is not None and not self._cleanup_task.done():
            return
        self._last_cleanup = now
        task = asyncio.create_task(self._run_cleanup(), name="airss-cleanup")
        self._cleanup_task = task
        task.add_done_callback(self._clear_cleanup_task)

    def _clear_cleanup_task(self, task: asyncio.Task[None]) -> None:
        if self._cleanup_task is task:
            self._cleanup_task = None

    def _kick_optimize(self) -> None:
        """按天节流地刷一次查询规划器统计。

        与清理同构：放在巡检里发起，借写锁与抓取自然串行，不必另外
        起定时器。`_last_optimize` 初值为 0，所以进程起来后的首轮巡检
        会立刻跑一次——上次运行期间的抓取可能已经改变了数据分布。
        """
        now = time.monotonic()
        if self._last_optimize and now - self._last_optimize < OPTIMIZE_INTERVAL_SECONDS:
            return
        self._last_optimize = now
        task = asyncio.create_task(self._run_optimize(), name="airss-optimize")
        self._optimize_task = task
        task.add_done_callback(self._clear_optimize_task)

    def _clear_optimize_task(self, task: asyncio.Task[None]) -> None:
        if self._optimize_task is task:
            self._optimize_task = None

    async def _run_optimize(self) -> None:
        try:
            await self.db.optimize()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 统计刷新失败不该影响抓取
            log.exception("刷新查询规划器统计失败")

    async def _run_cleanup(self) -> None:
        await self._cleanup_database()
        await self._cleanup_media()

    async def _cleanup_database(self) -> None:
        try:
            report = await feed_cleanup.run(self.db, now=self.clock.now())
            if report.contents_deleted or report.articles_deleted:
                log.info(
                    "定期清理：正文 %d 条、文章 %d 篇，释放 %.1f MB",
                    report.contents_deleted,
                    report.articles_deleted,
                    report.freed_bytes / 1048576,
                )
                await self._notify_cleanup(report)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 清理失败不该影响抓取
            log.exception("定期清理失败")

    async def _notify_cleanup(self, report: feed_cleanup.CleanupReport) -> None:
        """把这次清理的结果告诉全体用户。

        正文缓存是全局共用的，谁订阅的文章被清掉都不该由他自己去猜。
        收藏与稍后读的文章有保护不会被动，所以这不是坏消息。
        """
        from airss.reader import activity

        try:
            rows = await self.db.fetch_all("SELECT id FROM users")
            user_ids = [int(row["id"]) for row in rows]
            if not user_ids:
                return
            parts = []
            if report.contents_deleted:
                parts.append(f"清理了 {report.contents_deleted} 篇已抓取的正文缓存")
            if report.articles_deleted:
                parts.append(f"删除了 {report.articles_deleted} 篇过期文章")
            detail = "，".join(parts) + "。收藏与稍后读的内容不受影响。"
            await activity.record(
                self.db,
                user_ids=user_ids,
                kind=activity.KIND_CLEANUP,
                level=activity.LEVEL_INFO,
                title=f"自动清理完成，释放 {report.freed_bytes / 1048576:.1f} MB",
                detail=detail,
                link="/settings",
                now=self.clock.now(),
                coalesce=True,
            )
        except Exception:  # noqa: BLE001 - 通知失败不能让清理结果变失败
            log.exception("清理通知写入失败")


    async def _cleanup_media(self) -> None:
        """图片缓存的过期与超量回收。

        与数据库清理共用同一个每小时节拍：两者都是"删磁盘上的旧东西"，
        没必要各养一个定时器；分开 try 是为了数据库清理失败时图片仍会被回收。

        开关关掉后仍然要回收：此时 `proxy_media` 会直接 404，磁盘上的文件
        再也不会被读到；如果这里跟着一起跳过，那批文件就会永远占着几百 MB
        直到用户手动删目录。按同样的过期规则清理即可，反正是没人再用的东西。
        """
        if self.data_dir is None:
            return
        try:
            config = await feed_media.load_config(self.db)
            root = feed_media.cache_root(self.data_dir)
            freed = await feed_media.prune(
                root,
                max_age_seconds=config.max_age_seconds,
                max_bytes=config.max_bytes,
            )
            if freed:
                log.info("图片缓存回收：释放 %.1f MB", freed / 1048576)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("图片缓存清理失败")

    async def _fetch(self, feed_id: int, now: datetime) -> None:
        # 槽位已在 run_once 里 acquire，这里只负责执行与释放
        try:
            outcome = await feed_refresh.refresh_feed(
                self.db, feed_id, now=self.clock, data_dir=self.data_dir
            )
            if outcome.ok:
                log.info(
                    "源 %d 抓取成功：新增 %d 篇，更新 %d 篇",
                    feed_id,
                    outcome.inserted,
                    outcome.updated,
                )
                if outcome.inserted:
                    # 刚入库的文章趁热补抓：不然要等下一轮巡检（最长 30 秒），
                    # 用户这会儿点开就得盯着外抓转圈。
                    self._kick_backfill()
            else:
                log.warning("源 %d 抓取失败：%s", feed_id, outcome.error)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("源 %d 抓取过程中出现未处理错误", feed_id)
        finally:
            await self.queue.release(feed_id)


__all__ = ["Scheduler", "TICK_SECONDS"]
