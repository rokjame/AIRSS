"""用量计量与预算闸门。

两件事分开做：
1. `record()` 记一次真实调用。token 数用服务商返回的，成本按价目表估算。
2. `check_budget()` 在调用前预检，超限就拒绝或延后。

价目表写死在代码里而不是做成配置：管理员填错一个数量级会让预算
变成废纸，而价格只随模型换代变化——换代时改代码并升版本更安全。
表里没列的模型按 `UNKNOWN_PRICE` 计，宁可高估也别让成本静默归零。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from airss.ai.types import BACKGROUND_FEATURES, AiError, Usage, estimate_tokens
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 单位：micros（百万分之一美元）每 100 万 token。
# 数字取各家公开标价的量级，用于预算粗控，不作为账单依据。
_MICROS_PER_MTOKEN: dict[str, tuple[int, int]] = {
    # 模型前缀 → (输入, 输出)
    "gpt-4o-mini": (150_000, 600_000),
    "gpt-4o": (2_500_000, 10_000_000),
    "gpt-4.1-mini": (400_000, 1_600_000),
    "gpt-4.1": (2_000_000, 8_000_000),
    "o4-mini": (1_100_000, 4_400_000),
    "claude-3-5-haiku": (800_000, 4_000_000),
    "claude-3-5-sonnet": (3_000_000, 15_000_000),
    "claude-3-7-sonnet": (3_000_000, 15_000_000),
    "claude-sonnet-4": (3_000_000, 15_000_000),
    "claude-opus-4": (15_000_000, 75_000_000),
    "text-embedding-3-small": (20_000, 0),
    "text-embedding-3-large": (130_000, 0),
}

# 表里没有的模型：按中档对话模型估，让预算偏保守
UNKNOWN_PRICE: tuple[int, int] = (3_000_000, 15_000_000)


class BudgetExceeded(AiError):
    """预算不够。message 直接展示给用户。

    归到 `AiError` 之下：预算耗尽是正常运维状态，后台管线该按"暂停"处理，
    而不是当成代码缺陷打印 traceback。
    """

    def __init__(self, message: str, *, spent_micros: int, limit_micros: int) -> None:
        super().__init__(message)
        self.spent_micros = spent_micros
        self.limit_micros = limit_micros


@dataclass(frozen=True)
class UsageSummary:
    feature: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_micros: int

    @property
    def cost_usd(self) -> float:
        return self.cost_micros / 1_000_000


def price_of(model: str) -> tuple[int, int]:
    """按前缀匹配价目表。`gpt-4o-mini-2024-07-18` 会命中 `gpt-4o-mini`。"""
    name = model.strip().lower()
    # 长前缀优先，否则 gpt-4o 会抢走 gpt-4o-mini
    for prefix in sorted(_MICROS_PER_MTOKEN, key=len, reverse=True):
        if name.startswith(prefix):
            return _MICROS_PER_MTOKEN[prefix]
    return UNKNOWN_PRICE


def estimate_cost_micros(model: str, usage: Usage) -> int:
    input_price, output_price = price_of(model)
    return (
        usage.input_tokens * input_price + usage.output_tokens * output_price
    ) // 1_000_000


async def record(
    db: Database,
    *,
    feature: str,
    model: str,
    usage: Usage,
    now: datetime,
) -> int:
    """记一次调用，返回这次估算的成本（micros）。"""
    cost = estimate_cost_micros(model, usage)
    await db.execute(
        """
        INSERT INTO ai_usage (feature, model, input_tokens, output_tokens, cost_micros, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (feature, model, usage.input_tokens, usage.output_tokens, cost, to_iso(now)),
    )
    return cost


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def month_spent(db: Database, *, now: datetime) -> int:
    row = await db.fetch_one(
        "SELECT COALESCE(SUM(cost_micros), 0) AS total FROM ai_usage WHERE created_at >= ?",
        (to_iso(_month_start(now)),),
    )
    return int(row["total"]) if row is not None else 0


async def check_budget(
    db: Database,
    *,
    feature: str,
    limit_micros: int,
    now: datetime,
    model: str = "",
    estimated: Usage | None = None,
) -> None:
    """调用前的预算闸门。

    spec 允许两种处理方式："用户主动触发的操作仍可执行，或明确拒绝并说明原因"。
    这里统一选择"明确拒绝"，理由：
    - 静默放行会让预算形同虚设，管理员看到的是账单而不是报警；
    - 静默降级会让用户以为功能坏了（返回一个空摘要比报错更糟）；
    - 拒绝时必须把原因说清楚，接口层把 message 原样给用户看。

    后台任务额外多一道预检：即使当前没超，如果这次调用会把预算顶爆，
    也不开始——后台任务本来就是可以等的，把预算留给用户主动的操作。
    """
    if limit_micros <= 0:
        return  # 0 表示不限

    spent = await month_spent(db, now=now)

    if spent >= limit_micros:
        raise BudgetExceeded(
            f"本月 AI 用量已达上限（已用 ${spent / 1_000_000:.2f}，"
            f"上限 ${limit_micros / 1_000_000:.2f}）。"
            "可在设置中提高限额，或等下月重置。",
            spent_micros=spent,
            limit_micros=limit_micros,
        )

    if feature in BACKGROUND_FEATURES and estimated is not None:
        projected = spent + estimate_cost_micros(model, estimated)
        if projected > limit_micros:
            raise BudgetExceeded(
                "本月剩余 AI 预算不足以完成这个后台任务，已暂停。"
                "后台任务会在下月自动恢复，也可在设置中提高限额。",
                spent_micros=spent,
                limit_micros=limit_micros,
            )


def is_background(feature: str) -> bool:
    """后台任务在预算紧张时优先让路。"""
    return feature in BACKGROUND_FEATURES


async def summarize_by_feature(
    db: Database, *, since: datetime, until: datetime | None = None
) -> list[UsageSummary]:
    upper = to_iso(until or datetime.now(timezone.utc))
    rows = await db.fetch_all(
        """
        SELECT feature,
               COUNT(*) AS calls,
               COALESCE(SUM(input_tokens), 0)  AS input_tokens,
               COALESCE(SUM(output_tokens), 0) AS output_tokens,
               COALESCE(SUM(cost_micros), 0)   AS cost_micros
        FROM ai_usage
        WHERE created_at >= ? AND created_at < ?
        GROUP BY feature
        ORDER BY cost_micros DESC
        """,
        (to_iso(since), upper),
    )
    return [
        UsageSummary(
            feature=str(row["feature"]),
            calls=int(row["calls"]),
            input_tokens=int(row["input_tokens"]),
            output_tokens=int(row["output_tokens"]),
            cost_micros=int(row["cost_micros"]),
        )
        for row in rows
    ]


async def summarize_by_day(
    db: Database, *, since: datetime, until: datetime | None = None
) -> list[tuple[str, int, int]]:
    """按天聚合，返回 `(日期, 调用次数, 成本 micros)`。"""
    upper = to_iso(until or datetime.now(timezone.utc))
    rows = await db.fetch_all(
        """
        SELECT substr(created_at, 1, 10) AS day,
               COUNT(*) AS calls,
               COALESCE(SUM(cost_micros), 0) AS cost_micros
        FROM ai_usage
        WHERE created_at >= ? AND created_at < ?
        GROUP BY day
        ORDER BY day
        """,
        (to_iso(since), upper),
    )
    return [(str(row["day"]), int(row["calls"]), int(row["cost_micros"])) for row in rows]


def estimate_usage(prompt_chars: str, *, max_output_tokens: int) -> Usage:
    """调用前估一次用量，用于预检与截断判断。"""
    return Usage(
        input_tokens=estimate_tokens(prompt_chars),
        output_tokens=max_output_tokens,
    )


__all__ = [
    "UNKNOWN_PRICE",
    "BudgetExceeded",
    "UsageSummary",
    "check_budget",
    "estimate_cost_micros",
    "estimate_usage",
    "is_background",
    "month_spent",
    "price_of",
    "record",
    "summarize_by_day",
    "summarize_by_feature",
]
