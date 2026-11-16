import asyncio
from pathlib import Path

import pytest

from airss.lifecycle import SHUTDOWN_GRACE_SECONDS, Lifecycle


async def test_closers_run_in_reverse_order():
    order: list[str] = []
    lifecycle = Lifecycle()
    lifecycle.register("先登记", lambda: order.append("first"))
    lifecycle.register("后登记", lambda: order.append("second"))

    await lifecycle.shutdown()

    assert order == ["second", "first"]


async def test_async_closer_is_awaited():
    done: list[str] = []

    async def closer() -> None:
        await asyncio.sleep(0)
        done.append("closed")

    lifecycle = Lifecycle()
    lifecycle.register("异步", closer)
    await lifecycle.shutdown()

    assert done == ["closed"]


async def test_failing_closer_does_not_block_others():
    order: list[str] = []

    def broken() -> None:
        raise RuntimeError("炸了")

    lifecycle = Lifecycle()
    lifecycle.register("坏的", broken)
    lifecycle.register("好的", lambda: order.append("ok"))

    await lifecycle.shutdown()  # 不应该抛

    assert order == ["ok"]


async def test_waits_for_tracked_tasks():
    finished = asyncio.Event()

    async def job() -> None:
        await asyncio.sleep(0.05)
        finished.set()

    lifecycle = Lifecycle()
    lifecycle.track(asyncio.create_task(job()))

    await lifecycle.shutdown()

    assert finished.is_set()


async def test_cancels_tasks_exceeding_grace(monkeypatch):
    monkeypatch.setattr("airss.lifecycle.SHUTDOWN_GRACE_SECONDS", 0.05)

    async def stuck() -> None:
        await asyncio.sleep(60)

    lifecycle = Lifecycle()
    task = asyncio.create_task(stuck())
    lifecycle.track(task)

    await lifecycle.shutdown()

    assert task.cancelled()


async def test_shutdown_closes_database_without_wal(tmp_path: Path):
    """收尾后不应残留非空的 -wal，否则容器重启需要重放。"""
    from airss.store import Database

    db = Database(tmp_path / "airss.db")
    db.connect()
    await db.execute(
        "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, v TEXT)"
    )
    await db.execute("INSERT INTO t (v) VALUES ('x')")

    lifecycle = Lifecycle()
    lifecycle.register("数据库", db.close)
    await lifecycle.shutdown()

    wal = tmp_path / "airss.db-wal"
    assert not wal.exists() or wal.stat().st_size == 0
