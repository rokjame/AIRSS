"""时钟抽象，便于测试注入固定时间。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """返回带 UTC 时区的当前时间。"""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FrozenClock:
    """测试用：时间只在被显式推进时变化。"""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now = self._now + timedelta(**kwargs)


def to_iso(moment: datetime) -> str:
    """统一的时间存储格式：UTC、微秒精度、带 Z 后缀，字符串排序即时间排序。"""
    if moment.tzinfo is None:
        raise ValueError("时间必须带时区，避免本地时间与 UTC 混用")
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def from_iso(raw: str) -> datetime:
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw)
