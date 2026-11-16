"""认证流程：注册、登录、登出、会话解析。

关键约定：
- 登录失败不区分"邮箱不存在"与"密码错误"，两者返回同一个错误。
- 首个注册者自动成为 admin；之后注册的默认 member。
- 注册可被管理员关闭（settings 表 key = registration_open）。
- 请求体里的 user_id 一律忽略，身份只从 Cookie 推导。
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.auth import store
from airss.auth.password import hash_password, needs_rehash, verify_password
from airss.auth.tokens import hash_token, is_expired, new_session
from airss.store import settings_schema
from airss.store.clock import Clock, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 1024
# 只做最基本的形状校验，不追求 RFC 5322 完整实现；
# 真正的有效性由"能否收到邮件"决定，这里只挡明显的手滑。
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

REGISTRATION_OPEN_KEY = settings_schema.REGISTRATION_OPEN.key


class AuthError(Exception):
    """认证失败的统一基类。message 可直接展示给用户。"""

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class InvalidCredentials(AuthError):
    def __init__(self) -> None:
        super().__init__("邮箱或密码不正确", status=401)


class RegistrationClosed(AuthError):
    def __init__(self) -> None:
        super().__init__("本实例已关闭注册", status=403)


class EmailTaken(AuthError):
    def __init__(self) -> None:
        super().__init__("该邮箱已被注册", status=409)


@dataclass(frozen=True)
class LoginResult:
    """登录成功后的产物。token 是明文，只在响应的 Cookie 里出现一次。"""

    user: store.User
    token: str
    expires_at: datetime


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    cleaned = email.strip()
    if not EMAIL_PATTERN.match(cleaned):
        raise AuthError("邮箱格式不正确")
    if len(cleaned) > 254:
        raise AuthError("邮箱过长")
    return cleaned


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LENGTH} 位")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AuthError(f"密码不能超过 {MAX_PASSWORD_LENGTH} 位")


async def registration_open(db: Database) -> bool:
    row = await db.fetch_one("SELECT value FROM settings WHERE key = ?", (REGISTRATION_OPEN_KEY,))
    if row is None:
        return True  # 默认开放；首个用户必须能注册进来
    return bool(settings_schema.REGISTRATION_OPEN.coerce(str(row["value"])))


async def set_registration_open(db: Database, *, open_: bool, now: datetime) -> None:
    await db.execute(
        """
        INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (REGISTRATION_OPEN_KEY, settings_schema.REGISTRATION_OPEN.encode(open_), to_iso(now)),
    )


async def register(
    db: Database,
    clock: Clock,
    *,
    email: str,
    password: str,
    display_name: str = "",
) -> store.User:
    """注册。库里没有用户时，第一个注册者成为 admin。"""
    cleaned_email = validate_email(email)
    validate_password(password)

    is_first_user = await store.count_users(db) == 0
    if not is_first_user and not await registration_open(db):
        raise RegistrationClosed()

    try:
        user = await store.create_user(
            db,
            email=cleaned_email,
            password_hash=hash_password(password),
            role="admin" if is_first_user else "member",
            display_name=display_name.strip(),
            now=clock.now(),
        )
    except sqlite3.IntegrityError:
        raise EmailTaken() from None

    log.info(
        "新用户注册 id=%s role=%s%s",
        user.id,
        user.role,
        "（首个用户）" if is_first_user else "",
    )
    return user


async def login(
    db: Database,
    clock: Clock,
    *,
    email: str,
    password: str,
    ttl_days: int,
) -> LoginResult:
    user = await store.find_user_by_email(db, email)
    if user is None or not verify_password(password, user.password_hash):
        raise InvalidCredentials()

    # 参数升级后顺手把旧哈希换成新的，用户无感
    if needs_rehash(user.password_hash):
        try:
            await db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(password), user.id),
            )
        except sqlite3.Error:
            log.warning("重算密码哈希失败，不影响本次登录", exc_info=True)

    session, token_hash = new_session(user.id, clock, ttl_days=ttl_days)
    await store.create_session(
        db,
        user_id=user.id,
        token_hash=token_hash,
        now=clock.now(),
        expires_at=session.expires_at,
    )
    # 读回校验：写会话失败在这里暴露，而不是等到第一个请求才发现
    stored = await store.find_session(db, token_hash)
    if stored is None:
        raise AuthError("会话创建失败，请重试", status=500)

    return LoginResult(user=user, token=session.token, expires_at=session.expires_at)


async def resolve_session(
    db: Database, clock: Clock, token: str | None
) -> store.User | None:
    """把 Cookie 里的令牌换成用户。任何异常情况都返回 None。

    None 的含义是"未登录"，由调用方决定是 401 还是降级处理。
    """
    if not token:
        return None
    found = await store.find_session(db, hash_token(token))
    if found is None or found.revoked_at is not None:
        return None
    if is_expired(found.expires_at, clock):
        return None
    user = await store.find_user_by_id(db, found.user_id)
    if user is None:
        return None
    return user


async def logout(db: Database, clock: Clock, token: str | None) -> None:
    if token:
        await store.revoke_session(db, hash_token(token), clock.now())
