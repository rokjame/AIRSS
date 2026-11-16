"""认证接口：注册、登录、登出、当前用户、注册开关。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from airss.auth import service, store
from airss.auth.http import (
    CurrentUser,
    OptionalUser,
    clear_session_cookie,
    set_session_cookie,
)
from airss.auth.service import AuthError
from airss.auth.tokens import COOKIE_NAME
from airss.config import Config
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    # extra="ignore"：请求体里带的 user_id、role 等字段一律丢弃，
    # 身份和权限只能由服务端决定。
    model_config = ConfigDict(extra="ignore")

    # 长度交给 service 校验：Pydantic 的 422 与业务 400 混在一起时，
    # 前端要处理两套错误格式，提示文案也不一致。
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)
    display_name: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)


class UserResponse(BaseModel):
    id: int
    email: str
    display_name: str
    role: str

    @classmethod
    def from_user(cls, user: store.User) -> UserResponse:
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
        )


class AuthStatus(BaseModel):
    authenticated: bool
    user: UserResponse | None = None
    registration_open: bool = False
    # 库里还没有用户时前端要引导到"创建管理员"而不是"登录"
    needs_setup: bool = False


def _ctx(request: Request) -> tuple[Database, Clock, Config]:
    return request.app.state.db, request.app.state.clock, request.app.state.config


@router.get("/status")
async def auth_status(request: Request, user: OptionalUser) -> AuthStatus:
    db, _, _ = _ctx(request)
    return AuthStatus(
        authenticated=user is not None,
        user=UserResponse.from_user(user) if user else None,
        registration_open=await service.registration_open(db),
        needs_setup=await store.count_users(db) == 0,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(request: Request, payload: RegisterRequest, response: Response) -> UserResponse:
    db, clock, config = _ctx(request)
    try:
        user = await service.register(
            db,
            clock,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from None

    # 注册即登录：省掉一次多余的往返，避免用户刚填完密码又要再输一遍
    result = await service.login(
        db, clock, email=payload.email, password=payload.password, ttl_days=config.session_ttl_days
    )
    set_session_cookie(
        response,
        result.token,
        max_age_seconds=config.session_ttl_days * 86400,
        secure=config.cookie_secure,
    )
    return UserResponse.from_user(user)


@router.post("/login")
async def login(request: Request, payload: LoginRequest, response: Response) -> UserResponse:
    db, clock, config = _ctx(request)
    try:
        result = await service.login(
            db,
            clock,
            email=payload.email,
            password=payload.password,
            ttl_days=config.session_ttl_days,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from None

    set_session_cookie(
        response,
        result.token,
        max_age_seconds=config.session_ttl_days * 86400,
        secure=config.cookie_secure,
    )
    return UserResponse.from_user(result.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request) -> Response:
    db, clock, _ = _ctx(request)
    await service.logout(db, clock, request.cookies.get(COOKIE_NAME))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response)
    return response


@router.get("/me")
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.from_user(user)
