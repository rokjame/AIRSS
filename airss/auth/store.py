"""用户与会话的存储访问。

所有 SQL 集中在这里，路由层不写 SQL。这样"可见性过滤""角色校验"
这类安全规则只有一处实现，不会在新增接口时漏掉。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.store.clock import to_iso
from airss.store.db import Database


@dataclass(frozen=True)
class User:
    id: int
    email: str
    display_name: str
    role: str
    password_hash: str
    created_at: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _row_to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        email=row["email"],
        display_name=row["display_name"],
        role=row["role"],
        password_hash=row["password_hash"],
        created_at=row["created_at"],
    )


async def count_users(db: Database) -> int:
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM users")
    return int(row["n"]) if row else 0


async def create_user(
    db: Database,
    *,
    email: str,
    password_hash: str,
    role: str,
    display_name: str = "",
    now: datetime,
) -> User:
    """插入用户。邮箱唯一性冲突会抛 sqlite3.IntegrityError，由上层转成 409。"""
    created_at = to_iso(now)
    await db.execute(
        """
        INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (email, email.strip().lower(), display_name, password_hash, role, created_at),
    )
    row = await db.fetch_one(
        "SELECT id, email, display_name, role, password_hash, created_at "
        "FROM users WHERE email_lower = ?",
        (email.strip().lower(),),
    )
    if row is None:
        raise RuntimeError("用户插入后无法读回，数据库状态异常")
    return _row_to_user(row)


async def find_user_by_email(db: Database, email: str) -> User | None:
    row = await db.fetch_one(
        "SELECT id, email, display_name, role, password_hash, created_at "
        "FROM users WHERE email_lower = ?",
        (email.strip().lower(),),
    )
    return _row_to_user(row) if row else None


async def find_user_by_id(db: Database, user_id: int) -> User | None:
    row = await db.fetch_one(
        "SELECT id, email, display_name, role, password_hash, created_at "
        "FROM users WHERE id = ?",
        (user_id,),
    )
    return _row_to_user(row) if row else None


async def create_session(
    db: Database,
    *,
    user_id: int,
    token_hash: str,
    now: datetime,
    expires_at: datetime,
) -> None:
    await db.execute(
        """
        INSERT INTO sessions (user_id, token_hash, created_at, expires_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, token_hash, to_iso(now), to_iso(expires_at), to_iso(now)),
    )


@dataclass(frozen=True)
class SessionRow:
    id: int
    user_id: int
    expires_at: datetime
    revoked_at: datetime | None


async def find_session(db: Database, token_hash: str) -> SessionRow | None:
    row = await db.fetch_one(
        "SELECT id, user_id, expires_at, revoked_at FROM sessions WHERE token_hash = ?",
        (token_hash,),
    )
    if row is None:
        return None
    return SessionRow(
        id=row["id"],
        user_id=row["user_id"],
        expires_at=datetime.fromisoformat(row["expires_at"]),
        revoked_at=datetime.fromisoformat(row["revoked_at"]) if row["revoked_at"] else None,
    )


async def revoke_session(db: Database, token_hash: str, now: datetime) -> None:
    await db.execute(
        "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
        (to_iso(now), token_hash),
    )


async def touch_session(db: Database, token_hash: str, now: datetime) -> None:
    await db.execute(
        "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
        (to_iso(now), token_hash),
    )


async def purge_expired_sessions(db: Database, now: datetime) -> int:
    """清理过期会话。由调度器每日调用，避免表无限增长。"""
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM sessions WHERE expires_at < ?", (to_iso(now),))
    await db.execute("DELETE FROM sessions WHERE expires_at < ?", (to_iso(now),))
    return int(row["n"]) if row else 0
