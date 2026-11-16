"""HTTP 层的身份解析与权限校验。

规则集中在这里，路由只要声明 `user: User = Depends(require_user)` 就够：
- 身份只从 Cookie 推导，请求体里的 user_id 一律忽略
- 未登录访问受保护接口返回 401
- 非管理员访问管理接口返回 403
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status

from airss.auth import service, store
from airss.auth.tokens import COOKIE_NAME

log = logging.getLogger(__name__)


def _read_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE_NAME)


async def current_user_optional(request: Request) -> store.User | None:
    """解析出的用户，未登录返回 None。用于登录态可选的接口。"""
    db = getattr(request.app.state, "db", None)
    clock = getattr(request.app.state, "clock", None)
    if db is None or clock is None:
        return None
    return await service.resolve_session(db, clock, _read_token(request))


async def current_user(request: Request) -> store.User:
    user = await current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
        )
    return user


async def require_admin(user: store.User = Depends(current_user)) -> store.User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要管理员权限",
        )
    return user


CurrentUser = Annotated[store.User, Depends(current_user)]
OptionalUser = Annotated[store.User | None, Depends(current_user_optional)]
AdminUser = Annotated[store.User, Depends(require_admin)]


def set_session_cookie(
    response: Response,
    token: str,
    *,
    max_age_seconds: int,
    secure: bool,
) -> None:
    """下发会话 Cookie。

    httpOnly 挡住 XSS 读取；SameSite=Lax 既能随站内导航发送，
    又能挡住跨站 POST（不依赖 CSRF token 的第一道防线）。
    """
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")
