"""阅读统计与阅读报告的 HTTP 接口。

统计是纯查询，报告是异步任务（走 ai_jobs 那条已有的路）。

报告的默认取文范围来自 reading_events：用户"这段时间读过什么"才该进报告。
也允许显式传 article_ids，这样从前端选中几篇手动生成也走同一条路。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from airss.ai import report as ai_report
from airss.ai import service as ai_service
from airss.auth.http import CurrentUser
from airss.job import store as job_store
from airss.reader import stats as reading_stats
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/reading", tags=["reading"])

NOT_CONFIGURED = "本实例还没有配置 AI 服务，管理员可在设置中启用。"


class BucketResponse(BaseModel):
    bucket: str
    reads: int


class FeedSliceResponse(BaseModel):
    feed_id: int
    feed_title: str
    reads: int


class StatsResponse(BaseModel):
    period: str
    offset: int
    label: str
    start: str | None
    end: str
    reads: int
    articles: int
    feeds: int
    active_days: int
    series: list[BucketResponse]
    by_feed: list[FeedSliceResponse]
    by_hour: list[int]
    unread_backlog: int
    can_navigate: bool
    has_previous: bool
    has_next: bool
    tz_minutes: int


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    period: str = reading_stats.PERIOD_WEEK
    offset: int = 0
    tz_minutes: int = 0
    article_ids: list[int] | None = None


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


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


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


@router.get("/stats")
async def get_stats(
    request: Request,
    user: CurrentUser,
    period: str = Query(default=reading_stats.PERIOD_WEEK),
    offset: int = Query(default=0, ge=0, le=520),
    tz_minutes: int = Query(default=0, ge=-840, le=840),
) -> StatsResponse:
    db, clock = _ctx(request)
    try:
        summary = await reading_stats.summary(
            db,
            user_id=user.id,
            period=period,
            now=clock.now(),
            offset=offset,
            tz_minutes=tz_minutes,
        )
    except reading_stats.StatsError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    window = summary.period
    return StatsResponse(
        period=window.period,
        offset=window.offset,
        label=window.label,
        start=window.start.isoformat() if window.start else None,
        end=window.end.isoformat(),
        reads=summary.reads,
        articles=summary.articles,
        feeds=summary.feeds,
        active_days=summary.active_days,
        series=[BucketResponse(bucket=b.bucket, reads=b.reads) for b in summary.series],
        by_feed=[
            FeedSliceResponse(
                feed_id=item.feed_id, feed_title=item.feed_title, reads=item.reads
            )
            for item in summary.by_feed
        ],
        by_hour=summary.by_hour,
        unread_backlog=summary.unread_backlog,
        can_navigate=window.can_navigate,
        has_previous=window.has_previous,
        has_next=window.has_next,
        tz_minutes=summary.tz_minutes,
    )


@router.post("/report")
async def start_report(
    request: Request, payload: ReportRequest, user: CurrentUser
) -> JobResponse:
    db, clock = _ctx(request)
    box = request.app.state.secret_box
    now = clock.now()

    service = await ai_service.service_for(db, box, now=now)
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED
        )

    try:
        window = reading_stats.resolve_period(
            payload.period, now=now, offset=payload.offset, tz_minutes=payload.tz_minutes
        )
    except reading_stats.StatsError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    if payload.article_ids:
        article_ids = list(dict.fromkeys(payload.article_ids))[: ai_report.MAX_ARTICLES]
    else:
        article_ids = await ai_report.read_article_ids(
            db, user_id=user.id, start=window.start, end=window.end
        )
        article_ids = article_ids[: ai_report.MAX_ARTICLES]

    if len(article_ids) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{window.label} 内读过的文章不足两篇，先读几篇再生成报告",
        )

    job = await job_store.create(
        db,
        kind="reading_report",
        user_id=user.id,
        now=now,
        total=len(article_ids),
        payload={
            "article_ids": article_ids,
            "period": window.period,
            "label": window.label,
        },
    )
    ai_report.spawn(
        db,
        job_id=job.id,
        user_id=user.id,
        article_ids=article_ids,
        period_label=window.label,
        now=now,
        box=box,
        lifecycle=getattr(request.app.state, "lifecycle", None),
    )
    return _job_response(job)


__all__ = ["router"]
