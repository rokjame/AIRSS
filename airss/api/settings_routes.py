"""统一设置端点。

`GET` 返回已登记设置项的元信息与当前值，`PUT` 接收一个只含变化项的字典。
存在这个端点的理由不是"少写几个路由"，而是让新增设置项只需在
`airss.store.settings_schema` 里加一条：前端可以照着 `kind` 渲染控件，
不必为每一项再写一套 API 与表单。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from airss.auth.http import AdminUser
from airss.feed import ssrf
from airss.store import settings_schema
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsSnapshot(BaseModel):
    settings: list[dict[str, Any]]


class SettingsUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    values: dict[str, Any] = {}


class SettingsUpdateResponse(BaseModel):
    updated: dict[str, Any]


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


@router.get("")
async def get_settings(request: Request, admin: AdminUser) -> SettingsSnapshot:
    """只有管理员能读：这里会暴露实例级配置的全貌。"""
    db, _ = _ctx(request)
    return SettingsSnapshot(**await settings_schema.snapshot(db))


@router.put("")
async def update_settings(
    request: Request, payload: SettingsUpdateRequest, admin: AdminUser
) -> SettingsUpdateResponse:
    db, clock = _ctx(request)
    try:
        updated = await settings_schema.write(
            db, payload.values, now_iso=clock.now().isoformat()
        )
    except settings_schema.SettingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from None
    if updated:
        log.info("设置被更新：%s", ", ".join(sorted(updated)))
    if settings_schema.ALLOW_PRIVATE_NETWORKS.key in payload.values:
        # 抓取策略缓存在内存里，改完立刻同步，否则要等到重启才生效
        await ssrf.load_policy(db)
    return SettingsUpdateResponse(updated=updated)
