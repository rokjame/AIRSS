"""调度器测试：用假 refresh 替换真实抓取，只验证投递与去重逻辑。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from airss.feed import scheduler as scheduler_mod
from airss.feed import store
from airss.feed.refresh import RefreshOutcome
from airss.feed.scheduler import Scheduler
from airss.store.db import Database


def make_feed(db: Database, url: str, *, next_refresh_at: str | None = None) -> int:
    row = db.write_conn.execute(
        """
        INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at,
                           next_refresh_at)
        VALUES (?, ?, ?, 'rss', 'public', '2026-01-01T00:00:00.000000Z', ?)
        RETURNING id
        """,
        (url, url, url, next_refresh_at),
    ).fetchone()
    db.write_conn.commit()
    return int(row["id"])


@pytest.mark.asyncio
async def test_run_once_dispatches_due_feeds(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    async def fake_refresh(database, feed_id, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        calls.append(feed_id)
        await store.set_next_refresh(database, feed_id, now.now())
        return RefreshOutcome(feed_id=feed_id, ok=True, inserted=1)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", fake_refresh)

    due = make_feed(db, "https://a.example/feed")
    future = make_feed(
        db, "https://b.example/feed", next_refresh_at="2030-01-01T00:00:00.000000Z"
    )

    scheduler = Scheduler(db, clock)
    dispatched = await scheduler.run_once()
    assert dispatched == 1

    # 等投递出去的协程跑完
    for _ in range(50):
        if calls:
            break
        import asyncio

        await asyncio.sleep(0.01)

    assert calls == [due]
    assert future not in calls


@pytest.mark.asyncio
async def test_run_once_skips_feed_already_in_flight(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一个源被上一轮占着时，这一轮不该再投一次。"""
    make_feed(db, "https://a.example/feed")
    scheduler = Scheduler(db, clock)
    feed_id = (await store.feeds_due_for_refresh(db, now=clock.now()))[0].id

    monkeypatched = []

    async def fake_refresh(database, fid, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        monkeypatched.append(fid)
        return RefreshOutcome(feed_id=fid, ok=True)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", fake_refresh)

    # 手工占住槽位，模拟上一轮还没跑完
    assert await scheduler.queue.acquire(feed_id) is True
    assert await scheduler.run_once() == 0
    assert monkeypatched == []
    await scheduler.queue.release(feed_id)


@pytest.mark.asyncio
async def test_slot_released_even_when_refresh_raises(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_feed(db, "https://a.example/feed")

    async def boom(database, feed_id, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        raise RuntimeError("炸了")

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", boom)

    scheduler = Scheduler(db, clock)
    await scheduler.run_once()

    import asyncio

    for _ in range(50):
        if not scheduler.queue.in_flight:
            break
        await asyncio.sleep(0.01)

    assert scheduler.queue.in_flight == frozenset()
    # 槽位真的还回来了，可以再抓一轮
    assert await scheduler.queue.acquire(1) is True
    await scheduler.queue.release(1)


@pytest.mark.asyncio
async def test_start_and_stop(db: Database, clock, monkeypatch: pytest.MonkeyPatch) -> None:
    make_feed(db, "https://a.example/feed")

    async def fake_refresh(database, feed_id, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        return RefreshOutcome(feed_id=feed_id, ok=True)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", fake_refresh)

    scheduler = Scheduler(db, clock, tick_seconds=0.02)
    scheduler.start()
    assert scheduler.running
    await scheduler.stop()
    assert not scheduler.running


@pytest.mark.asyncio
async def test_loop_survives_tick_error(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一轮巡检抛异常不该让调度器退出。"""
    calls = 0

    async def flaky(database, now, *, limit=100):  # noqa: ANN001, ANN202
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("偶发")
        return []

    monkeypatch.setattr(scheduler_mod.store, "feeds_due_for_refresh", flaky)

    scheduler = Scheduler(db, clock, tick_seconds=0.02)
    scheduler.start()

    import asyncio

    for _ in range(100):
        if calls >= 2:
            break
        await asyncio.sleep(0.01)

    assert scheduler.running
    assert calls >= 2
    await scheduler.stop()


def test_next_refresh_is_persisted(db: Database) -> None:
    """到期时间必须落库，否则重启后所有源都从头开始等。"""
    feed_id = make_feed(db, "https://a.example/feed")
    row = db.write_conn.execute(
        "SELECT next_refresh_at FROM feeds WHERE id = ?", (feed_id,)
    ).fetchone()
    assert row["next_refresh_at"] is None  # 新源立即可抓


@pytest.mark.asyncio
async def test_stop_waits_for_in_flight_fetch(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """退出时必须等在途抓取写完，否则数据库会在写入途中被关掉。"""
    import asyncio

    make_feed(db, "https://a.example/feed")
    finished = asyncio.Event()

    async def slow_refresh(database, feed_id, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.05)
        finished.set()
        return RefreshOutcome(feed_id=feed_id, ok=True, inserted=1)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", slow_refresh)

    scheduler = Scheduler(db, clock)
    await scheduler.run_once()
    assert scheduler.in_flight == 1

    await scheduler.stop()

    assert finished.is_set()
    assert scheduler.in_flight == 0


@pytest.mark.asyncio
async def test_stop_cancels_fetch_exceeding_grace(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """卡死的抓取不该拖住整个退出流程。"""
    make_feed(db, "https://a.example/feed")
    monkeypatch.setattr(scheduler_mod, "SHUTDOWN_GRACE_SECONDS", 0.05)

    async def stuck(database, feed_id, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        import asyncio

        await asyncio.sleep(60)
        return RefreshOutcome(feed_id=feed_id, ok=True)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", stuck)

    scheduler = Scheduler(db, clock)
    await scheduler.run_once()
    task = next(iter(scheduler._fetch_tasks))

    await scheduler.stop()

    assert task.cancelled()
    assert scheduler.in_flight == 0


def test_utc_clock_used(db: Database, clock) -> None:
    assert clock.now().tzinfo == timezone.utc
    assert isinstance(clock.now(), datetime)


class RecordingPipeline:
    """只记调用次数；`run_once` 的返回形状与真管线一致即可。"""

    def __init__(self, *, delay: float = 0.0, fail: bool = False) -> None:
        self.calls = 0
        self.delay = delay
        self.fail = fail
        self.finished = False

    async def run_once(self):  # noqa: ANN202
        import asyncio

        from airss.search.pipeline import PipelineResult

        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        self.finished = True
        if self.fail:
            raise RuntimeError("管线炸了")
        return PipelineResult(embedded=1)


@pytest.mark.asyncio
async def test_run_once_kicks_pipeline(db: Database, clock) -> None:
    """巡检结束要顺手把补建工作丢出去，不然入库后永远不建索引。"""
    import asyncio

    pipeline = RecordingPipeline()
    scheduler = Scheduler(db, clock, pipeline=pipeline)

    await scheduler.run_once()
    for _ in range(50):
        if pipeline.calls:
            break
        await asyncio.sleep(0.01)

    assert pipeline.calls == 1
    await scheduler.stop()


@pytest.mark.asyncio
async def test_pipeline_failure_does_not_stop_scheduler(db: Database, clock) -> None:
    """管线抛异常只记日志，抓取调度必须继续跑。"""
    import asyncio

    pipeline = RecordingPipeline(fail=True)
    scheduler = Scheduler(db, clock, pipeline=pipeline)

    await scheduler.run_once()
    for _ in range(50):
        if pipeline.finished:
            break
        await asyncio.sleep(0.01)
    assert pipeline.finished

    # 再跑一轮，管线仍然会被再次触发（不会因为上次失败就永久停摆）
    await scheduler.run_once()
    for _ in range(50):
        if pipeline.calls >= 2:
            break
        await asyncio.sleep(0.01)
    assert pipeline.calls >= 2
    await scheduler.stop()


@pytest.mark.asyncio
async def test_stop_waits_for_running_pipeline(db: Database, clock) -> None:
    """退出时要在关库之前等管线写完——它正在写向量。"""
    pipeline = RecordingPipeline(delay=0.05)
    scheduler = Scheduler(db, clock, pipeline=pipeline)

    await scheduler.run_once()
    await scheduler.stop()

    assert pipeline.finished


class RecordingBackfill:
    """只记调用次数；真补抓的挑篇与限量在 tests/test_backfill.py 里验。"""

    def __init__(self, *, delay: float = 0.0) -> None:
        self.calls = 0
        self.delay = delay
        self.finished = False

    async def run_once(self) -> int:
        import asyncio

        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        self.finished = True
        return 1


@pytest.mark.asyncio
async def test_run_once_kicks_backfill(db: Database, clock) -> None:
    """巡检要顺手把正文补抓丢出去，不然新文章永远等用户点开才抓。"""
    import asyncio

    backfill = RecordingBackfill()
    scheduler = Scheduler(db, clock, backfill=backfill)

    await scheduler.run_once()
    for _ in range(50):
        if backfill.calls:
            break
        await asyncio.sleep(0.01)

    assert backfill.calls == 1
    await scheduler.stop()


@pytest.mark.asyncio
async def test_backfill_is_not_stacked_when_still_running(db: Database, clock) -> None:
    """上一轮没跑完时再巡检，不能再起一条——否则会重复抓同一批。"""
    import asyncio

    backfill = RecordingBackfill(delay=0.2)
    scheduler = Scheduler(db, clock, backfill=backfill)

    await scheduler.run_once()
    await scheduler.run_once()
    await scheduler.run_once()
    await scheduler.stop()

    assert backfill.calls == 1


@pytest.mark.asyncio
async def test_stop_waits_for_running_backfill(db: Database, clock) -> None:
    """补抓在写 article_contents，关库之前必须等它写完。"""
    backfill = RecordingBackfill(delay=0.05)
    scheduler = Scheduler(db, clock, backfill=backfill)

    await scheduler.run_once()
    await scheduler.stop()

    assert backfill.finished


@pytest.mark.asyncio
async def test_scheduler_works_without_backfill(db: Database, clock) -> None:
    """没给 backfill（比如设置里关掉）时调度器照常跑，不该 NPE。"""
    scheduler = Scheduler(db, clock)
    assert await scheduler.run_once() == 0
    await scheduler.stop()


@pytest.mark.asyncio
async def test_new_articles_trigger_backfill_immediately(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抓完源发现新文章就趁热补正文，不等下一轮巡检。

    巡检间隔 30 秒，用户可能就在这半分钟里点开刚到的文章；
    等巡检才补抓，他仍然要盯着外抓转圈。
    """
    import asyncio

    feed_id = make_feed(db, "https://a.example/feed")

    async def fake_refresh(database, fid, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        return RefreshOutcome(feed_id=fid, ok=True, inserted=3)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", fake_refresh)

    backfill = RecordingBackfill()
    scheduler = Scheduler(db, clock, backfill=backfill)
    await scheduler.queue.acquire(feed_id)
    await scheduler._fetch(feed_id, clock.now())

    for _ in range(50):
        if backfill.calls:
            break
        await asyncio.sleep(0.01)
    assert backfill.calls == 1
    await scheduler.stop()


@pytest.mark.asyncio
async def test_failed_or_empty_fetch_does_not_trigger_backfill(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有新文章时不该白白多跑一次补抓巡检。"""
    import asyncio

    feed_id = make_feed(db, "https://a.example/feed")

    async def fake_refresh(database, fid, *, now, client=None, resolver=None, data_dir=None):  # noqa: ANN001, ANN202
        return RefreshOutcome(feed_id=fid, ok=True, inserted=0)

    monkeypatch.setattr(scheduler_mod.feed_refresh, "refresh_feed", fake_refresh)

    backfill = RecordingBackfill()
    scheduler = Scheduler(db, clock, backfill=backfill)
    await scheduler.queue.acquire(feed_id)
    await scheduler._fetch(feed_id, clock.now())
    await asyncio.sleep(0.05)

    assert backfill.calls == 0
    await scheduler.stop()


@pytest.mark.asyncio
async def test_cleanup_media_runs_even_when_cache_disabled(
    db: Database, clock, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开关关掉后仍要回收。

    关掉之后 `/api/media/proxy` 直接 404，磁盘上的文件再也不会被读到；
    如果清理也跟着跳过，那批文件就永远占着空间，只能等用户手动删目录。
    """
    from airss.feed import media as media_mod

    media_mod._total_bytes = None
    monkeypatch.setattr(media_mod, "_total_bytes", None)

    root = media_mod.cache_root(tmp_path)
    stale = root / "aa" / "deadbeef.png"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    old = 1_600_000_000.0  # 2020 年，远超 7 天
    import os

    os.utime(stale, (old, old))

    # 默认配置就是关闭
    config = await media_mod.load_config(db)
    assert config.enabled is False

    scheduler = Scheduler(db, clock, data_dir=tmp_path)
    await scheduler._cleanup_media()

    assert not stale.exists()


@pytest.mark.asyncio
async def test_kick_cleanup_does_not_start_second_run(
    db: Database, clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上一轮清理没跑完时不能再起一轮。

    VACUUM 在大库上可能超过一小时，两个清理任务会争同一把写锁，
    而且第二个的 DELETE 看不到第一个的成果——白跑一遍还拖慢抓取。
    """
    import asyncio

    started = 0
    release = asyncio.Event()

    async def slow_cleanup(self) -> None:  # noqa: ANN001
        nonlocal started
        started += 1
        await release.wait()

    monkeypatch.setattr(Scheduler, "_run_cleanup", slow_cleanup)

    scheduler = Scheduler(db, clock, data_dir=None)
    scheduler._kick_cleanup()
    await asyncio.sleep(0)  # 让第一轮跑起来

    # 时间已经过了节流窗口，唯一拦住第二轮的就是"上一轮还在跑"
    scheduler._last_cleanup = 0.0
    scheduler._kick_cleanup()
    await asyncio.sleep(0)

    assert started == 1

    release.set()
    await scheduler.stop()


@pytest.mark.asyncio
async def test_pipeline_is_not_started_twice_concurrently(db: Database, clock) -> None:
    """上一轮还没跑完时不能再来一轮：会重复写向量、重复花钱。"""
    import asyncio

    pipeline = RecordingPipeline(delay=0.1)
    scheduler = Scheduler(db, clock, pipeline=pipeline)

    await scheduler.run_once()
    await scheduler.run_once()  # 上一轮的管线还在跑
    await asyncio.sleep(0.15)

    assert pipeline.calls == 1
    await scheduler.stop()
