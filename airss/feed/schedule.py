"""失败退避与自适应刷新间隔。

两个都在"一次抓取结束后算下一次何时抓"的同一个决策点上，放在一起便于对照。
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta

# 退避：从第 BASE_FAILURES 次失败开始生效，每多一次失败翻倍，封顶 MAX_BACKOFF。
# 前两次失败不推迟，因为瞬时故障（网络抖动、源临时 502）重试一次通常就好。
BASE_FAILURES = 3
BASE_DELAY = timedelta(minutes=30)
MAX_BACKOFF = timedelta(hours=6)
MAX_BACKOFF_COUNT = 7

# 自适应间隔
MIN_INTERVAL = timedelta(minutes=5)
MAX_INTERVAL = timedelta(hours=24)
DEFAULT_INTERVAL = timedelta(minutes=30)
# 用最近多少天估算发布频率
SAMPLE_DAYS = 30
# 至少要有这么多篇才值得算平均间隔，否则单篇文章会产生荒谬的值
MIN_SAMPLES = 5
# 启动错峰窗口
STAGGER_WINDOW_SECONDS = 300


def backoff_delay(failure_count: int) -> timedelta:
    """按连续失败次数算退避时长。成功抓取后调用方把 failure_count 清零。

    第 1、2 次失败返回 0，第 3 次起 30 分钟，之后每次翻倍，
    第 7 次及以上固定 6 小时——封顶是为了让"源站长期挂掉"不至于退到几天后，
    用户修好源之后不想等太久。
    """
    if failure_count < BASE_FAILURES:
        return timedelta(0)

    exponent = min(failure_count, MAX_BACKOFF_COUNT) - BASE_FAILURES
    delay = BASE_DELAY * (2**exponent)
    return min(delay, MAX_BACKOFF)


def refresh_interval(published_times: list[datetime], *, override_minutes: int | None = None) -> timedelta:
    """根据历史发布时间估算下一次刷新间隔。

    `override_minutes` 是用户在源上手工设置的固定间隔，优先级最高。
    """
    if override_minutes is not None and override_minutes > 0:
        return timedelta(minutes=override_minutes)

    if len(published_times) < MIN_SAMPLES:
        return DEFAULT_INTERVAL

    ordered = sorted(published_times)
    gaps = [
        (later - earlier).total_seconds()
        for earlier, later in zip(ordered, ordered[1:])
        if later > earlier
    ]
    if len(gaps) < MIN_SAMPLES - 1:
        return DEFAULT_INTERVAL

    median_gap = statistics.median(gaps)
    # 取中位数置信度高于均值：一条被修正过的旧文章能把均值拉爆。
    half = timedelta(seconds=median_gap / 2)
    return max(MIN_INTERVAL, min(MAX_INTERVAL, half))


def stagger_offset(feed_id: int, total_feeds: int) -> timedelta:
    """启动错峰：让所有源不要在同一秒涌出。

    用 feed_id 取模而不是随机数——同一源每次重启落在同一个位置，
    便于排查"某个源总是不刷新"这类问题。
    注意这里不对 total_feeds 取模后再取模，直接用 id % 窗口秒数更均匀。
    """
    if total_feeds <= 1:
        return timedelta(0)
    return timedelta(seconds=feed_id % STAGGER_WINDOW_SECONDS)


def next_refresh_time(
    now: datetime,
    *,
    failure_count: int,
    published_times: list[datetime],
    override_minutes: int | None = None,
) -> datetime:
    """抓取结束后算下一次该抓的时刻。失败时退避优先级高于正常间隔。"""
    delay = backoff_delay(failure_count)
    if delay > timedelta(0):
        return now + delay
    return now + refresh_interval(published_times, override_minutes=override_minutes)
