"""settings 表的读写。

值一律存字符串。需要结构的地方（例如 AI 配置）自己 JSON 一下，
不要给每种类型加一套读写函数——settings 是键值表，不是 schema。
"""

from __future__ import annotations

import sqlite3

from airss.store.clock import to_iso
from airss.store.db import Database

__all__ = ["get", "set_value", "get_many", "delete"]


async def get(db: Database, key: str, default: str | None = None) -> str | None:
    row = await db.fetch_one("SELECT value FROM settings WHERE key = ?", (key,))
    return str(row["value"]) if row is not None else default


async def get_many(db: Database, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    placeholders = ",".join("?" * len(keys))
    rows = await db.fetch_all(
        f"SELECT key, value FROM settings WHERE key IN ({placeholders})", tuple(keys)
    )
    return {str(row["key"]): str(row["value"]) for row in rows}


async def set_value(db: Database, key: str, value: str) -> None:
    await db.run_write(_set_sync, key, value)


def _set_sync(conn: sqlite3.Connection, key: str, value: str) -> None:
    from datetime import datetime, timezone

    now_iso = to_iso(datetime.now(timezone.utc))
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                       updated_at = excluded.updated_at
        """,
        (key, value, now_iso),
    )


async def delete(db: Database, key: str) -> None:
    await db.execute("DELETE FROM settings WHERE key = ?", (key,))
