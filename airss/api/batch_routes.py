"""批量阅读总结与异步任务的 HTTP 接口。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from airss.ai import batch as ai_batch
from airss.ai import service as ai_service
from airss.ai.crypto import SecretBox
from airss.auth.http import CurrentUser
from airss.job import store as job_store
from airss.reader import articles as article_store
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["ai"])

NOT_CONFIGURED = "本实例还没有配置 AI 服务，管理员可在设置中启用。"


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # 两种指定方式：显式 article_ids，或者按列表范围取（scope + filter）
    article_ids: list[int] | None = None
    scope: str = "all"
    feed_id: int | None = None
    category: str = ""
    filter: str = "unread"
    limit: int = 50


class JobResponse(BaseModel):
    id: int
    kind: str
    status: str
    progress: int
    total: int
    result: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str


def _job_response(job: job_store.Job) -> JobResponse:
    return JobResponse(
        id=job.id,
        kind=job.kind,
        status=job.status,
        progress=job.progress,
        total=job.total,
        result=job.result,
        error=job.error,
        created_at=job.created_at.isoformat(),
        updated_at=job.updated_at.isoformat(),
    )


def _ctx(request: Request) -> tuple[Database, Clock, SecretBox]:
    return request.app.state.db, request.app.state.clock, request.app.state.secret_box


async def _collect_ids(
    db: Database, *, user_id: int, payload: BatchRequest
) -> list[int]:
    """按请求选文章。显式 id 优先，否则按列表范围取。"""
    if payload.article_ids:
        return payload.article_ids[: ai_batch.MAX_ARTICLES]

    limit = max(1, min(payload.limit, ai_batch.MAX_ARTICLES))
    page = await article_store.list_articles(
        db,
        user_id=user_id,
        scope=payload.scope,
        feed_id=payload.feed_id,
        category=payload.category,
        filter_=payload.filter,
        cursor=None,
        page_size=limit,
    )
    return [row.id for row in page.articles]


@router.post("/batch")
async def start_batch(
    request: Request, payload: BatchRequest, user: CurrentUser
) -> JobResponse:
    db, clock, box = _ctx(request)
    service = await ai_service.service_for(db, box, now=clock.now())
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED
        )

    article_ids = await _collect_ids(db, user_id=user.id, payload=payload)
    if not article_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="所选范围里没有文章"
        )

    now = clock.now()
    job = await job_store.create(
        db,
        kind="batch_summary",
        user_id=user.id,
        now=now,
        total=len(article_ids),
        payload={"article_ids": article_ids},
    )
    ai_batch.spawn(
        db,
        job_id=job.id,
        user_id=user.id,
        article_ids=article_ids,
        now=now,
        box=box,
        lifecycle=getattr(request.app.state, "lifecycle", None),
    )
    return _job_response(job)


@router.get("/jobs")
async def list_jobs(
    request: Request, user: CurrentUser, limit: int = Query(default=20, ge=1, le=100)
) -> list[JobResponse]:
    db, _, _ = _ctx(request)
    jobs = await job_store.list_recent(db, user_id=user.id, limit=limit)
    return [_job_response(job) for job in jobs]


@router.get("/jobs/{job_id}")
async def get_job(request: Request, job_id: int, user: CurrentUser) -> JobResponse:
    db, _, _ = _ctx(request)
    job = await job_store.get(db, job_id, user_id=user.id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return _job_response(job)


__all__ = ["router"]
