import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from airss.feed.queue import FetchQueue
from airss.feed.schedule import (
    DEFAULT_INTERVAL,
    MAX_BACKOFF,
    MAX_INTERVAL,
    MIN_INTERVAL,
    backoff_delay,
    next_refresh_time,
    refresh_interval,
    stagger_offset,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------- 退避 ----------


@pytest.mark.parametrize(
    "count,expected_minutes",
    [
        (0, 0),
        (1, 0),
        (2, 0),
        (3, 30),
        (4, 60),
        (5, 120),
        (6, 240),
        (7, 360),
        (8, 360),
        (50, 360),
    ],
)
def test_backoff_sequence(count: int, expected_minutes: int):
    assert backoff_delay(count) == timedelta(minutes=expected_minutes)


def test_backoff_never_exceeds_cap():
    for count in range(0, 40):
        assert backoff_delay(count) <= MAX_BACKOFF


# ---------- 自适应间隔 ----------


def test_interval_defaults_without_history():
    assert refresh_interval([]) == DEFAULT_INTERVAL
    assert refresh_interval([NOW] * 4) == DEFAULT_INTERVAL


def test_interval_is_half_the_median_gap():
    times = [NOW + timedelta(hours=2 * i) for i in range(10)]
    # 中位间隔 2 小时 → 1 小时
    assert refresh_interval(times) == timedelta(hours=1)


def test_interval_clamps_to_minimum():
    times = [NOW + timedelta(minutes=2 * i) for i in range(10)]
    assert refresh_interval(times) == MIN_INTERVAL


def test_interval_clamps_to_maximum():
    times = [NOW + timedelta(days=10 * i) for i in range(10)]
    assert refresh_interval(times) == MAX_INTERVAL


def test_median_resists_one_outlier():
    """一篇被源方修正的老文章会把均值拉爆，中位数不受影响。"""
    times = [NOW + timedelta(hours=i) for i in range(9)]
    times.append(NOW - timedelta(days=90))
    assert refresh_interval(times) == timedelta(minutes=30)


def test_override_beats_history():
    times = [NOW + timedelta(hours=6 * i) for i in range(10)]
    assert refresh_interval(times, override_minutes=15) == timedelta(minutes=15)


def test_zero_override_is_ignored():
    times = [NOW + timedelta(hours=6 * i) for i in range(10)]
    assert refresh_interval(times, override_minutes=0) != timedelta(0)


def test_duplicate_timestamps_do_not_produce_zero_gaps():
    times = [NOW] * 10
    assert refresh_interval(times) == DEFAULT_INTERVAL


# ---------- 下次时间 ----------


def test_failure_takes_priority_over_interval():
    result = next_refresh_time(
        NOW, failure_count=5, published_times=[NOW + timedelta(hours=i) for i in range(10)]
    )
    assert result == NOW + timedelta(hours=2)


def test_success_uses_interval():
    result = next_refresh_time(
        NOW, failure_count=0, published_times=[NOW + timedelta(hours=i) for i in range(10)]
    )
    assert result == NOW + timedelta(minutes=30)


def test_stagger_is_stable_per_feed():
    assert stagger_offset(7, 100) == stagger_offset(7, 100)
    assert stagger_offset(3, 100) != stagger_offset(4, 100)


def test_single_feed_has_no_stagger():
    assert stagger_offset(1, 1) == timedelta(0)


def test_stagger_fits_in_window():
    for feed_id in range(0, 50):
        assert stagger_offset(feed_id, 50) < timedelta(minutes=5)


# ---------- 并发队列 ----------


async def test_same_feed_is_skipped_when_in_flight():
    queue = FetchQueue(concurrency=4)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow():
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    task = asyncio.create_task(queue.run(1, slow))
    await started.wait()

    # 同源第二次提交应立即被拒，而不是排队
    assert await queue.acquire(1) is False

    release.set()
    await task
    assert calls == 1


async def test_global_concurrency_is_limited():
    queue = FetchQueue(concurrency=2)
    peak = 0
    active = 0
    running = asyncio.Event()

    async def work():
        nonlocal peak, active
        active += 1
        peak = max(peak, active)
        running.set()
        await asyncio.sleep(0.05)
        active -= 1

    await asyncio.gather(*(queue.run(feed_id, work) for feed_id in range(6)))
    assert peak <= 2


async def test_slot_is_released_after_failure():
    queue = FetchQueue(concurrency=1)

    async def boom():
        raise RuntimeError("抓取炸了")

    with pytest.raises(RuntimeError):
        await queue.run(1, boom)

    assert queue.in_flight == frozenset()

    async def ok():
        return None

    assert await queue.run(1, ok) is True


async def test_concurrent_submissions_of_same_feed_only_run_once():
    """spec 4.8 的验收条件：用计数桩断言只抓一次。"""
    queue = FetchQueue(concurrency=3)
    calls = 0

    async def counting():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)

    results = await asyncio.gather(*(queue.run(42, counting) for _ in range(5)))
    assert calls == 1
    assert results.count(True) == 1
