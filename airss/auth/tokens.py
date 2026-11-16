"""不透明会话令牌。

选择不透明随机串 + 服务端哈希存储，而不是 JWT：
- 撤销立即生效（JWT 只能等过期，或额外维护黑名单，等于又存了一份状态）
- 库泄露也拿不到可用令牌（只存哈希）
- 不需要密钥轮换，少一个配置项

代价是每次请求要查一次库。会话表按 token_hash 有唯一索引，
这是主键级查询，比验签贵不了多少。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

TOKEN_BYTES = 32
COOKIE_NAME = "airss_session"


class Clock(Protocol):
    def now(self) -> datetime: ...


def generate_token() -> str:
    """URL 安全、无填充的随机串，约 43 字符。"""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """存库的是哈希。令牌本身是高熵随机串，不需要加盐慢哈希。"""
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Session:
    token: str
    user_id: int
    expires_at: datetime


def new_session(
    user_id: int,
    clock: Clock,
    *,
    ttl_days: int,
) -> tuple[Session, str]:
    """返回（会话对象，待存库的 token_hash）。

    调用方负责把 hash 写进 sessions 表，明文令牌只出现在响应 Cookie 里。
    """
    now = clock.now()
    session = Session(
        token=generate_token(),
        user_id=user_id,
        expires_at=now + timedelta(days=ttl_days),
    )
    return session, hash_token(session.token)


def is_expired(expires_at: datetime, clock: Clock) -> bool:
    return clock.now() >= expires_at
