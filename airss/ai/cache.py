"""AI 结果缓存。

缓存键由"内容指纹 + 处理类型 + 目标语言 + 模型 + 提示词版本"组成。

为什么必须有 `content_hash` 而不是只用 article_id：源站会改正文，
改完后旧摘要就是错的，但 article_id 没变。只按 id 缓存会让用户一直
看到过期结论。

为什么必须有 `prompt_version`：改提示词时只把版本号 +1，
旧结果仍然留在库里可读，新请求走新提示词。避免了"改一次提示词
就得清空全部缓存"和"永远用着旧提示词"的两难。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from airss.store.clock import from_iso, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 摘要/翻译这类结果对"同一内容"是确定的，给一个较长的默认有效期。
# 真正的失效手段是 content_hash 与 prompt_version。
DEFAULT_TTL_DAYS = 90


def content_hash(text: str) -> str:
    """内容指纹。取 sha256 前 32 位十六进制，够用且短。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def cache_key(
    *,
    content_hash_value: str,
    feature: str,
    model: str,
    prompt_version: str,
    lang: str = "",
) -> str:
    """把参与缓存的维度拼成稳定的键。

    顺序固定并显式分隔，不能靠字符串拼接猜边界：
    `a|b` 与 `ab|` 会撞键。
    """
    raw = "\x1f".join([content_hash_value, feature, lang, model, prompt_version])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheEntry:
    payload: dict[str, object]
    created_at: datetime


async def get(db: Database, key: str, *, now: datetime) -> CacheEntry | None:
    row = await db.fetch_one(
        "SELECT payload, created_at, expires_at FROM ai_cache WHERE cache_key = ?", (key,)
    )
    if row is None:
        return None

    expires_raw = row["expires_at"]
    if expires_raw and from_iso(str(expires_raw)) <= now:
        return None

    try:
        payload = json.loads(str(row["payload"]))
    except json.JSONDecodeError:
        log.warning("缓存内容损坏，已忽略：%s", key)
        return None
    if not isinstance(payload, dict):
        return None

    return CacheEntry(payload=payload, created_at=from_iso(str(row["created_at"])))


async def put(
    db: Database,
    key: str,
    *,
    feature: str,
    payload: dict[str, object],
    now: datetime,
    ttl_days: int = DEFAULT_TTL_DAYS,
) -> None:
    expires = to_iso(now + timedelta(days=ttl_days)) if ttl_days > 0 else None
    await db.execute(
        """
        INSERT INTO ai_cache (cache_key, feature, payload, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(cache_key) DO UPDATE SET payload = excluded.payload,
                                             created_at = excluded.created_at,
                                             expires_at = excluded.expires_at
        """,
        (key, feature, json.dumps(payload, ensure_ascii=False), to_iso(now), expires),
    )


async def purge_expired(db: Database, *, now: datetime) -> int:
    """清掉过期条目。由每日维护任务调用，不在请求路径上跑。"""
    return await db.run_write(_purge_sync, "expires_at IS NOT NULL AND expires_at <= ?", to_iso(now))


async def purge_feature(db: Database, feature: str) -> int:
    """整类清空。换模型或提示词大改时用得上。"""
    return await db.run_write(_purge_sync, "feature = ?", feature)


async def purge_all(db: Database) -> int:
    return await db.run_write(_purge_all_sync)


async def purge_key(db: Database, key: str) -> None:
    """删单条。用户点"重新生成"时用。"""
    await db.execute("DELETE FROM ai_cache WHERE cache_key = ?", (key,))


def _purge_sync(conn: sqlite3.Connection, where: str, param: str) -> int:
    cursor = conn.execute(f"DELETE FROM ai_cache WHERE {where}", (param,))
    return max(0, cursor.rowcount)


def _purge_all_sync(conn: sqlite3.Connection) -> int:
    cursor = conn.execute("DELETE FROM ai_cache")
    return max(0, cursor.rowcount)


__all__ = [
    "DEFAULT_TTL_DAYS",
    "CacheEntry",
    "cache_key",
    "content_hash",
    "get",
    "purge_all",
    "purge_expired",
    "purge_feature",
    "purge_key",
    "put",
]
