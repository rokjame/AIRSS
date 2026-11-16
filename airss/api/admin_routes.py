"""管理接口：用户列表与注册开关。仅 admin 可访问。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, status
from pydantic import BaseModel

from airss.api.auth_routes import UserResponse
from airss.auth import service, store
from airss.auth.http import AdminUser
from airss.config import Config
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class SettingsResponse(BaseModel):
    registration_open: bool
    user_count: int


class RegistrationRequest(BaseModel):
    open: bool


def _ctx(request: Request) -> tuple[Database, Clock, Config]:
    return request.app.state.db, request.app.state.clock, request.app.state.config


@router.get("/users")
async def list_users(request: Request, admin: AdminUser) -> list[UserResponse]:
    db, _, _ = _ctx(request)
    rows = await db.fetch_all(
        "SELECT id, email, display_name, role, password_hash, created_at "
        "FROM users ORDER BY created_at ASC"
    )
    return [UserResponse.from_user(store._row_to_user(row)) for row in rows]


@router.get("/settings")
async def get_settings(request: Request, admin: AdminUser) -> SettingsResponse:
    db, _, _ = _ctx(request)
    return SettingsResponse(
        registration_open=await service.registration_open(db),
        user_count=await store.count_users(db),
    )


@router.put("/settings/registration", status_code=status.HTTP_204_NO_CONTENT)
async def set_registration(
    request: Request, payload: RegistrationRequest, admin: AdminUser
) -> None:
    db, clock, _ = _ctx(request)
    await service.set_registration_open(db, open_=payload.open, now=clock.now())
    log.info("注册开关被设为 %s", payload.open)
