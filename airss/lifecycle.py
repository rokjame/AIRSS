"""应用级生命周期的收尾编排。

SIGTERM 到达后 uvicorn 会先停收新请求，再触发 lifespan 的退出分支。
退出顺序必须是：停调度器 → 等待在途抓取 → 关数据库（触发 WAL checkpoint）。
顺序错了会留下 -wal 文件，或者让写连接在还有写入时被关掉。
"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)

# 在途抓取最多等这么久；超时后放弃等待，抓取任务随事件循环一起结束。
SHUTDOWN_GRACE_SECONDS = 20.0


class Lifecycle:
    """收集需要按序关闭的后台组件。"""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[object]] = set()
        self._closers: list[tuple[str, object]] = []
        self._closing = asyncio.Event()

    def track(self, task: asyncio.Task[object]) -> None:
        """登记后台任务，退出时等待它们结束。"""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def register(self, name: str, closer: object) -> None:
        """登记可关闭组件，按登记顺序的逆序关闭。"""
        self._closers.append((name, closer))

    @property
    def closing(self) -> asyncio.Event:
        return self._closing

    async def shutdown(self) -> None:
        self._closing.set()

        for name, closer in reversed(self._closers):
            try:
                result = closer()  # type: ignore[operator]
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                log.exception("关闭 %s 失败", name)

        if self._tasks:
            pending = [t for t in self._tasks if not t.done()]
            if pending:
                log.info("等待 %d 个在途任务结束（上限 %.0fs）", len(pending), SHUTDOWN_GRACE_SECONDS)
                done, still = await asyncio.wait(pending, timeout=SHUTDOWN_GRACE_SECONDS)
                if still:
                    log.warning("有 %d 个任务未在 %.0fs 内结束，强制取消", len(still), SHUTDOWN_GRACE_SECONDS)
                    for task in still:
                        task.cancel()
                    await asyncio.gather(*still, return_exceptions=True)
                else:
                    log.info("在途任务已全部结束（%d 个）", len(done))
