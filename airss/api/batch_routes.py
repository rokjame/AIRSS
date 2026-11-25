"""批量阅读总结与异步任务的 HTTP 接口。"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from airss.ai import batch as ai_batch
from airss.ai import service as ai_service
from airss.ai.citations import cited_indices
from airss.ai.crypto import SecretBox
from airss.ai.prompts import BATCH_QA
from airss.ai.skills import apply_skill_prompt, get_skill
from airss.ai.types import FEATURE_CHAT, ProviderError
from airss.ai.usage import BudgetExceeded
from airss.api.sse import error_event, named_event, stream_response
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


class BatchAskTurn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str = "user"
    content: str = ""


class BatchAskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = ""
    history: list[BatchAskTurn] = []
    article_ids: list[int] | None = None
    scope: str = "all"
    feed_id: int | None = None
    category: str = ""
    filter: str = "unread"
    limit: int = 15
    skill: str = ""
    model: str = ""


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


def _render_batch_history(turns: list[BatchAskTurn]) -> str:
    kept = [turn for turn in turns if turn.content.strip()][-12:]
    if not kept:
        return "（无）"
    return "\n".join(
        f"{'用户' if turn.role == 'user' else '助手'}：{turn.content.strip()}"
        for turn in kept
    )


def _render_batch_context(targets: list[ai_batch.BatchTarget]) -> tuple[str, dict[int, ai_batch.BatchTarget]]:
    """按篇均分输入预算，拼成带 [1]、[2] 编号的多篇研读上下文。"""
    per_article = max(600, (ai_service.MAX_INPUT_CHARS - 1200) // max(1, len(targets)))
    blocks: list[str] = []
    by_index: dict[int, ai_batch.BatchTarget] = {}
    for idx, target in enumerate(targets, start=1):
        by_index[idx] = target
        excerpt, truncated = ai_service.truncate(target.body.strip(), limit=per_article)
        suffix = "…" if truncated else ""
        blocks.append(f"[{idx}] 《{target.title}》\n{excerpt}{suffix}")
    return "\n\n---\n\n".join(blocks), by_index


@router.post("/batch/ask/stream")
async def batch_ask_stream(
    request: Request, payload: BatchAskRequest, user: CurrentUser
):
    """助手批量分析流式接口：按当前范围取多篇文章摘要/正文并流式分析，无需向量模型。"""
    db, clock, box = _ctx(request)
    service = await ai_service.service_for(db, box, now=clock.now())
    if not service.configured:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)

    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先输入问题")

    try:
        _, resolved_model = service.resolve_model(FEATURE_CHAT, model=payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    skill_spec = get_skill(payload.skill)
    prompt = apply_skill_prompt(BATCH_QA, payload.skill)
    capped_limit = max(1, min(payload.limit, 25))
    ids = await _collect_ids(
        db,
        user_id=user.id,
        payload=BatchRequest(
            article_ids=payload.article_ids[:capped_limit] if payload.article_ids else None,
            scope=payload.scope,
            feed_id=payload.feed_id,
            category=payload.category,
            filter=payload.filter,
            limit=capped_limit,
        ),
    )
    targets = await ai_batch.load_targets(db, user_id=user.id, article_ids=ids)

    async def generate():
        yield named_event(
            json.dumps(
                {"model": resolved_model, "skill": skill_spec.id if skill_spec else ""},
                ensure_ascii=False,
            ),
            "meta",
        )
        if not targets:
            yield "当前筛选范围内暂无可用于分析的文章内容，请尝试切换为「全部」或先刷新订阅源。"
            return

        context, by_index = _render_batch_context(targets)
        answer: list[str] = []
        try:
            async for piece in service.stream(
                feature=FEATURE_CHAT,
                prompt=prompt,
                values={
                    "count": str(len(targets)),
                    "context": context,
                    "history": _render_batch_history(payload.history),
                    "question": question,
                },
                model=payload.model,
            ):
                answer.append(piece)
                yield piece
        except (BudgetExceeded, ProviderError) as exc:
            yield error_event(str(exc))
            return
        except Exception:  # noqa: BLE001
            log.exception("批量流式分析失败")
            yield error_event("分析时出错，请稍后重试")
            return

        citations = [
            {
                "index": index,
                "article_id": target.article_id,
                "title": target.title,
                "text": target.body[:240],
            }
            for index in cited_indices("".join(answer))
            if (target := by_index.get(index)) is not None
        ]
        if citations:
            yield named_event(json.dumps({"citations": citations}, ensure_ascii=False), "citations")

    return stream_response(generate())


__all__ = ["router"]
