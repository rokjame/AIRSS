"""存储清理接口。仅 admin。

清理作用于整个库（article_contents 是全局共享的），一个普通成员的
"清理"会改变所有人的阅读体验，所以必须收在管理员这一层。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from airss.auth.http import AdminUser
from airss.feed import cleanup
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/storage", tags=["storage"])


class CleanupConfigPayload(BaseModel):
    enabled: bool | None = None
    content_retention_days: int | None = Field(default=None, ge=0, le=3650)
    article_retention_days: int | None = Field(default=None, ge=0, le=3650)


class CleanupConfigResponse(BaseModel):
    enabled: bool
    content_retention_days: int
    article_retention_days: int


class CleanupReportResponse(BaseModel):
    run_at: str
    dry_run: bool
    contents_deleted: int
    articles_deleted: int
    protected_articles: int
    cleanable_contents: int
    bytes_before: int
    bytes_after: int
    freed_bytes: int
    vacuumed: bool

    @classmethod
    def from_report(cls, report: cleanup.CleanupReport) -> "CleanupReportResponse":
        return cls(
            run_at=report.run_at,
            dry_run=report.dry_run,
            contents_deleted=report.contents_deleted,
            articles_deleted=report.articles_deleted,
            protected_articles=report.protected_articles,
            cleanable_contents=report.cleanable_contents,
            bytes_before=report.bytes_before,
            bytes_after=report.bytes_after,
            freed_bytes=report.freed_bytes,
            vacuumed=report.vacuumed,
        )


class CleanupStatsResponse(BaseModel):
    config: CleanupConfigResponse
    db_size_bytes: int
    cleanable_contents: int
    protected_articles: int
    last_run_at: str | None = None
    last_report: CleanupReportResponse | None = None


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


@router.get("/cleanup", response_model=CleanupStatsResponse)
async def get_cleanup(request: Request, admin: AdminUser) -> CleanupStatsResponse:
    db, clock = _ctx(request)
    data = await cleanup.stats(db, now=clock.now())
    config = data["config"]
    assert isinstance(config, dict)
    previous = data.get("last_report")
    return CleanupStatsResponse(
        config=CleanupConfigResponse(**config),
        db_size_bytes=int(data["db_size_bytes"]),  # type: ignore[arg-type]
        cleanable_contents=int(data["cleanable_contents"]),  # type: ignore[arg-type]
        protected_articles=int(data["protected_articles"]),  # type: ignore[arg-type]
        last_run_at=data.get("last_run_at"),  # type: ignore[arg-type]
        last_report=CleanupReportResponse(**previous) if isinstance(previous, dict) else None,
    )


@router.put("/cleanup", response_model=CleanupConfigResponse)
async def set_cleanup(
    request: Request, payload: CleanupConfigPayload, admin: AdminUser
) -> CleanupConfigResponse:
    db, _clock = _ctx(request)
    config = await cleanup.save_config(
        db,
        enabled=payload.enabled,
        content_days=payload.content_retention_days,
        article_days=payload.article_retention_days,
    )
    log.info(
        "清理设置被设为 enabled=%s content=%sd article=%sd",
        config.enabled,
        config.content_retention_days,
        config.article_retention_days,
    )
    return CleanupConfigResponse(
        enabled=config.enabled,
        content_retention_days=config.content_retention_days,
        article_retention_days=config.article_retention_days,
    )


@router.post("/cleanup/preview", response_model=CleanupReportResponse)
async def preview_cleanup(request: Request, admin: AdminUser) -> CleanupReportResponse:
    """先算一遍，让用户看清"会删多少"再决定。

    dry_run 下仍然要求功能已启用；否则两个保留期都是 0，算出来永远是 0，
    界面会显得坏掉了。
    """
    db, clock = _ctx(request)
    report = await cleanup.preview(db, now=clock.now())
    return CleanupReportResponse.from_report(report)


@router.post("/cleanup/run", response_model=CleanupReportResponse)
async def run_cleanup(request: Request, admin: AdminUser) -> CleanupReportResponse:
    db, clock = _ctx(request)
    report = await cleanup.run(db, now=clock.now())
    log.info(
        "手动清理：正文 %d 条、文章 %d 篇、释放 %d 字节",
        report.contents_deleted,
        report.articles_deleted,
        report.freed_bytes,
    )
    return CleanupReportResponse.from_report(report)
