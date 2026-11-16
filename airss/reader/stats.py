"""阅读统计：这段时间读了什么。

口径写在 SQL 里而不是 Python 里：一个用户一年的事件可能上万条，取回内存
再按天分组不如让 SQLite 一次聚合完。

**时区是参数，不是常量。** 服务端不假定用户在哪个时区——浏览器把
`-new Date().getTimezoneOffset()` 传上来，"11 月 9 日读了 5 篇"才会和
用户看到的日历一致。默认 0（按 UTC 切日），对脚本调用者是明确行为。

**只统计 reading_events，不看 user_article_state。** 后者只保留最后一次
状态变更时间，点完已读再点收藏，阅读时间就被覆盖了；按它统计会把一批
文章算到错误的日子里。事件表只追加、不改写，删文章时随外键级联清掉。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from airss.store.clock import to_iso
from airss.store.db import Database

PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIOD_YEAR = "year"
PERIOD_ALL = "all"

PERIODS = (PERIOD_WEEK, PERIOD_MONTH, PERIOD_YEAR, PERIOD_ALL)

# 一年的逐日序列有 365 个点，画在手机上是废的；按月聚合更可读。
MAX_DAILY_BUCKETS = 62
TOP_FEEDS = 12


class StatsError(ValueError):
    """参数不合法。message 可直接展示。"""


@dataclass(frozen=True)
class Period:
    """一个统计窗口。`start` 为 None 表示不限起点（全部）。"""

    period: str
    offset: int
    start: datetime | None
    end: datetime
    label: str
    bucket: str  # day | month

    @property
    def can_navigate(self) -> bool:
        return self.period != PERIOD_ALL

    @property
    def has_next(self) -> bool:
        return self.can_navigate and self.offset > 0

    @property
    def has_previous(self) -> bool:
        return self.can_navigate


def _shift(moment: datetime, tz_minutes: int) -> datetime:
    return moment + timedelta(minutes=tz_minutes)


def _local_wall(moment: datetime, tz_minutes: int) -> datetime:
    """UTC 时刻 → 用户本地的"墙上时间"（仍带 UTC 标记，只为做日期算术）。"""
    return moment + timedelta(minutes=tz_minutes)


def _to_instant(local_wall: datetime, tz_minutes: int) -> datetime:
    """本地墙上时间 → 真正的 UTC 时刻。

    窗口边界要拿去和 `occurred_at`（存的是 UTC ISO）比较，必须是真实时刻；
    只在本地墙上时间里做"周一""月初"这类日历判断。
    """
    return (local_wall - timedelta(minutes=tz_minutes)).replace(tzinfo=timezone.utc)


def _local_month_start(moment: datetime, tz_minutes: int) -> datetime:
    local = _local_wall(moment, tz_minutes)
    floored = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return _to_instant(floored, tz_minutes)


def _add_months(moment: datetime, months: int) -> datetime:
    month_index = moment.month - 1 + months
    year = moment.year + month_index // 12
    month = month_index % 12 + 1
    return moment.replace(year=year, month=month)


def resolve_period(
    period: str, *, now: datetime, offset: int = 0, tz_minutes: int = 0
) -> Period:
    """算出一个统计窗口。

    `offset` 是"往回几期"：0 = 当前期，1 = 上一期，以此类推。
    负数没有意义，直接拒绝而不是当成 0——静默纠正会让翻页按钮点着没反应。
    """
    if period not in PERIODS:
        raise StatsError(f"未知的统计周期：{period}")
    if offset < 0:
        raise StatsError("offset 不能为负")
    if not -840 <= tz_minutes <= 840:
        raise StatsError("时区偏移超出范围")

    moment = now.astimezone(timezone.utc)

    if period == PERIOD_ALL:
        return Period(
            period=period,
            offset=0,
            start=None,
            end=moment,
            label="总计",
            bucket="month",
        )

    if period == PERIOD_WEEK:
        # 周一为一周之始：国内与多数欧洲日历习惯，也和 MrRSS 一致。
        # 必须在本地墙上时间里找周一：UTC 的 2026-03-11 09:00 在东八区是周三，
        # 但同一时刻的日界已经落在 UTC 的 03-10，"周一"差一天。
        local = _local_wall(moment, tz_minutes)
        monday = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=local.weekday()
        )
        monday -= timedelta(days=7 * offset)
        start = _to_instant(monday, tz_minutes)
        end = _to_instant(monday + timedelta(days=7), tz_minutes)
        return Period(
            period=period,
            offset=offset,
            start=start,
            end=end,
            label=f"{monday.strftime('%Y-%m-%d')} ~ {(monday + timedelta(days=6)).strftime('%Y-%m-%d')}",
            bucket="day",
        )

    if period == PERIOD_MONTH:
        base = _local_month_start(moment, tz_minutes)
        start = _add_months(base, -offset)
        end = _add_months(start, 1)
        local_start = _shift(start, tz_minutes)
        return Period(
            period=period,
            offset=offset,
            start=start,
            end=end,
            label=local_start.strftime("%Y 年 %m 月"),
            bucket="day",
        )

    local_year = _shift(moment, tz_minutes).year - offset
    start = datetime(local_year, 1, 1, tzinfo=timezone.utc) - timedelta(minutes=tz_minutes)
    end = datetime(local_year + 1, 1, 1, tzinfo=timezone.utc) - timedelta(minutes=tz_minutes)
    return Period(
        period=period,
        offset=offset,
        start=start,
        end=end,
        label=f"{local_year} 年",
        bucket="month" if offset == 0 or period == PERIOD_YEAR else "day",
    )


@dataclass(frozen=True)
class Bucket:
    bucket: str
    reads: int


@dataclass(frozen=True)
class FeedSlice:
    feed_id: int
    feed_title: str
    reads: int


@dataclass(frozen=True)
class Summary:
    period: Period
    reads: int
    articles: int
    feeds: int
    active_days: int
    series: list[Bucket]
    by_feed: list[FeedSlice]
    by_hour: list[int]
    unread_backlog: int
    tz_minutes: int


def _modifier(tz_minutes: int) -> str:
    return f"{tz_minutes:+d} minutes"


def _range_sql(period: Period, column: str) -> tuple[str, list[object]]:
    """拼出 `column >= ? AND column < ?` 片段；不限起点时只留上界。"""
    if period.start is None:
        return f"{column} < ?", [to_iso(period.end)]
    return f"{column} >= ? AND {column} < ?", [to_iso(period.start), to_iso(period.end)]


def _summary_sync(
    conn: sqlite3.Connection,
    user_id: int,
    period: Period,
    tz_minutes: int,
) -> Summary:
    where, params = _range_sql(period, "e.occurred_at")
    modifier = _modifier(tz_minutes)

    totals = conn.execute(
        f"""
        SELECT COUNT(*) AS reads,
               COUNT(DISTINCT e.article_id) AS articles,
               COUNT(DISTINCT a.feed_id) AS feeds,
               COUNT(DISTINCT strftime('%Y-%m-%d', e.occurred_at, ?)) AS active_days
        FROM reading_events e
        JOIN articles a ON a.id = e.article_id
        WHERE e.user_id = ? AND {where}
        """,
        (modifier, user_id, *params),
    ).fetchone()

    if period.bucket == "day":
        bucket_expr = "strftime('%Y-%m-%d', e.occurred_at, ?)"
    else:
        bucket_expr = "strftime('%Y-%m', e.occurred_at, ?)"

    rows = conn.execute(
        f"""
        SELECT {bucket_expr} AS bucket, COUNT(*) AS reads
        FROM reading_events e
        WHERE e.user_id = ? AND {where}
        GROUP BY bucket
        ORDER BY bucket
        """,
        (modifier, user_id, *params),
    ).fetchall()

    series = [Bucket(bucket=str(row["bucket"]), reads=int(row["reads"])) for row in rows]
    if len(series) > MAX_DAILY_BUCKETS and period.bucket == "day":
        # 兜底：全量查询落进日粒度时，退回按月，别给前端 365 个点。
        rows = conn.execute(
            f"""
            SELECT strftime('%Y-%m', e.occurred_at, ?) AS bucket, COUNT(*) AS reads
            FROM reading_events e
            WHERE e.user_id = ? AND {where}
            GROUP BY bucket
            ORDER BY bucket
            """,
            (modifier, user_id, *params),
        ).fetchall()
        series = [Bucket(bucket=str(row["bucket"]), reads=int(row["reads"])) for row in rows]

    feed_rows = conn.execute(
        f"""
        SELECT a.feed_id AS feed_id,
               COALESCE(NULLIF(s.custom_title, ''), f.title, '') AS feed_title,
               COUNT(*) AS reads
        FROM reading_events e
        JOIN articles a ON a.id = e.article_id
        JOIN feeds f ON f.id = a.feed_id
        LEFT JOIN subscriptions s ON s.user_id = e.user_id AND s.feed_id = a.feed_id
        WHERE e.user_id = ? AND {where}
        GROUP BY a.feed_id
        ORDER BY reads DESC, a.feed_id
        LIMIT {TOP_FEEDS}
        """,
        (user_id, *params),
    ).fetchall()

    hour_rows = conn.execute(
        f"""
        SELECT CAST(strftime('%H', e.occurred_at, ?) AS INTEGER) AS hour, COUNT(*) AS reads
        FROM reading_events e
        WHERE e.user_id = ? AND {where}
        GROUP BY hour
        """,
        (modifier, user_id, *params),
    ).fetchall()

    by_hour = [0] * 24
    for row in hour_rows:
        hour = int(row["hour"])
        if 0 <= hour < 24:
            by_hour[hour] = int(row["reads"])

    backlog = conn.execute(
        "SELECT COALESCE(SUM(unread_count), 0) AS n FROM subscriptions WHERE user_id = ?",
        (user_id,),
    ).fetchone()

    return Summary(
        period=period,
        reads=int(totals["reads"]) if totals else 0,
        articles=int(totals["articles"]) if totals else 0,
        feeds=int(totals["feeds"]) if totals else 0,
        active_days=int(totals["active_days"]) if totals else 0,
        series=series,
        by_feed=[
            FeedSlice(
                feed_id=int(row["feed_id"]),
                feed_title=str(row["feed_title"]),
                reads=int(row["reads"]),
            )
            for row in feed_rows
        ],
        by_hour=by_hour,
        unread_backlog=int(backlog["n"]) if backlog else 0,
        tz_minutes=tz_minutes,
    )


async def summary(
    db: Database,
    *,
    user_id: int,
    period: str,
    now: datetime,
    offset: int = 0,
    tz_minutes: int = 0,
) -> Summary:
    resolved = resolve_period(period, now=now, offset=offset, tz_minutes=tz_minutes)
    return await db.run_read_conn(_summary_sync, user_id, resolved, tz_minutes)


def _record_sync(
    conn: sqlite3.Connection, user_id: int, article_ids: list[int], now_iso: str
) -> None:
    if not article_ids:
        return
    conn.executemany(
        "INSERT INTO reading_events (user_id, article_id, occurred_at) VALUES (?, ?, ?)",
        [(user_id, int(article_id), now_iso) for article_id in article_ids],
    )


async def record_reads(
    db: Database, *, user_id: int, article_ids: list[int], now_iso: str
) -> None:
    await db.run_write(_record_sync, user_id, article_ids, now_iso)


__all__ = [
    "MAX_DAILY_BUCKETS",
    "PERIOD_ALL",
    "PERIOD_MONTH",
    "PERIOD_WEEK",
    "PERIOD_YEAR",
    "PERIODS",
    "TOP_FEEDS",
    "Bucket",
    "FeedSlice",
    "Period",
    "StatsError",
    "Summary",
    "record_reads",
    "resolve_period",
    "summary",
]
