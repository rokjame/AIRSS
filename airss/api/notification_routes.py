"""应用内通知的 HTTP 接口。

通知是「没人主动触发、却影响到了你」的事件记录。用户自己的操作有即时
反馈，不进通知栏——否则真正的坏消息会被淹没。

全部端点都只操作本人数据，因此只要求登录，不需要管理员。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from airss.auth.http import CurrentUser
from airss.reader import activity
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


class NotificationItem(BaseModel):
    id: int
    kind: str
    level: str
    title: str
    detail: str
    link: str | None
    created_at: str
    read: bool


class NotificationList(BaseModel):
    items: list[NotificationItem]
    next_cursor: int | None
    unread: int


class MarkReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 不传表示全部已读；传空数组是「没有选中任何一条」，不是全读
    ids: list[int] | None = Field(default=None, max_length=200)


class MarkReadResponse(BaseModel):
    updated: int
    unread: int


class ClearResponse(BaseModel):
    deleted: int


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


@router.get("", response_model=NotificationList)
async def list_notifications(
    request: Request,
    user: CurrentUser,
    limit: int = Query(default=activity.DEFAULT_LIMIT, ge=1, le=activity.MAX_LIMIT),
    cursor: int | None = Query(default=None, ge=1),
    unread_only: bool = Query(default=False),
) -> NotificationList:
    db, _ = _ctx(request)
    entries, next_cursor = await activity.list_entries(
        db, user_id=user.id, limit=limit, cursor=cursor, unread_only=unread_only
    )
    unread = await activity.unread_count(db, user_id=user.id)
    return NotificationList(
        items=[NotificationItem(**entry.to_json()) for entry in entries],
        next_cursor=next_cursor,
        unread=unread,
    )


@router.get("/unread")
async def get_unread(request: Request, user: CurrentUser) -> dict[str, int]:
    """只查未读数。

    前端每轮询一次都要更新徽标，而列表本身没人看时不必拉。
    单列 count 查询走部分索引，比取 40 条再算长度便宜。
    """
    db, _ = _ctx(request)
    return {"unread": await activity.unread_count(db, user_id=user.id)}


@router.post("/read", response_model=MarkReadResponse)
async def mark_read(
    payload: MarkReadRequest, request: Request, user: CurrentUser
) -> MarkReadResponse:
    db, clock = _ctx(request)
    updated = await activity.mark_read(
        db, user_id=user.id, ids=payload.ids, now=clock.now()
    )
    unread = await activity.unread_count(db, user_id=user.id)
    return MarkReadResponse(updated=updated, unread=unread)


@router.delete("", response_model=ClearResponse)
async def clear_all(request: Request, user: CurrentUser) -> ClearResponse:
    """清空本人的通知历史。

    不做「只清已读」这一类细分：通知总数上限 200 条，留着已读的也没人回翻。
    """
    db, _ = _ctx(request)
    return ClearResponse(deleted=await activity.clear(db, user_id=user.id))
