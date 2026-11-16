"""OPML 导入导出与客户端变更轮询。

OPML 导入逐条处理：一次几十个源里坏一两个是常态，整体回滚会让用户
"一个都没导进去，还不知道是哪个坏了"。所以接口恒返回 200 + 明细，
失败清单交给前端逐条展示。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel

from airss.auth.http import CurrentUser
from airss.opml import export as opml_export
from airss.opml import import_ as opml_import
from airss.opml import parse as opml_parse
from airss.reader import changes as change_store
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["opml"])

# 导入上限。OPML 文件本身很小，几十 KB 已经能装下几百个源；
# 给到 2MB 是为了容纳带大段说明文字的导出文件。
MAX_IMPORT_BYTES = 2 * 1024 * 1024


class ImportResponse(BaseModel):
    imported: int = 0
    skipped: int = 0
    failed: list[dict[str, str]] = []


class ChangeResponse(BaseModel):
    """客户端轮询的变更标识。

    `article_seq` 是所有订阅源共用的全局修订号，`user_seq` 是本人的
    状态/订阅变更号。前端两个都存，任一变化就拉一次数据。
    """

    article_seq: int = 0
    user_seq: int = 0
    # 未读总数：省掉一次 /counts 查询
    unread_total: int = 0


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


@router.post("/opml/import")
async def import_opml(
    request: Request, user: CurrentUser, file: UploadFile
) -> ImportResponse:
    db, clock = _ctx(request)
    data = await file.read()
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)}MB 上限",
        )
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件是空的")

    try:
        entries = opml_parse.parse(data)
    except opml_parse.OpmlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not entries:
        return ImportResponse()

    result = await opml_import.import_entries(
        db,
        user_id=user.id,
        entries=entries,
        now=clock.now(),
        is_admin=user.is_admin,
    )
    return ImportResponse(
        imported=result.imported, skipped=result.skipped, failed=result.failed
    )


@router.get("/opml/export")
async def export_opml(request: Request, user: CurrentUser) -> Response:
    """导出本人订阅。文件名固定，浏览器会按它落盘。"""
    db, _ = _ctx(request)
    data = await opml_export.export_for_user(db, user.id)
    return Response(
        content=data,
        media_type="text/x-opml; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{opml_export.filename()}"'
        },
    )


@router.get("/changes")
async def poll_changes(request: Request, user: CurrentUser) -> ChangeResponse:
    """变更轮询。

    只读两个计数器，不扫文章表——前端每 5 秒问一次，这里必须够便宜。
    `article_seq` 变化说明有本地可见的新文章（入库时按订阅者逐个推进
    `user_seq`，所以别人的私有源不会惊动你）。
    """
    db, _ = _ctx(request)
    article_seq = await change_store.article_revision(db)
    user_seq = await change_store.user_change_seq(db, user.id)
    total_row = await db.fetch_one(
        "SELECT COALESCE(SUM(unread_count), 0) AS n FROM subscriptions WHERE user_id = ?",
        (user.id,),
    )
    return ChangeResponse(
        article_seq=article_seq,
        user_seq=user_seq,
        unread_total=int(total_row["n"]) if total_row else 0,
    )


class RecomputeResponse(BaseModel):
    fixed: int = 0


@router.post("/counts/recompute")
async def recompute_counts(request: Request, user: CurrentUser) -> RecomputeResponse:
    """按真实文章数校正未读计数。前端不需要调，留给"角标明显不对"时的自助修复。"""
    db, _ = _ctx(request)
    from airss.reader import state as state_store

    fixes = await state_store.recompute_unread(db, user.id)
    if fixes:
        await change_store.bump_user_change_seq(db, user.id)
    return RecomputeResponse(fixed=len(fixes))


__all__ = ["router", "MAX_IMPORT_BYTES"]
