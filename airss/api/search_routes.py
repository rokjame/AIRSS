"""语义检索、事件聚合、标签与实体接口。

搜索接口在未配置向量模型时返回 200 + `enabled=false`，与 AI 辅助接口
保持同一套降级约定：前端只需判断一个字段，不用区分 4xx 与 5xx。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from airss.ai.crypto import SecretBox
from airss.ai.service import AiError
from airss.ai.types import ProviderError
from airss.api.embeddings import embedding_setup, query_vector
from airss.auth.http import AdminUser, CurrentUser
from airss.reader.articles import article_for_user
from airss.search import enrich, events, related, vectors
from airss.store import settings_schema
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])

DISABLED_REASON = "本实例还没有配置向量模型，语义检索不可用。"


class SearchHit(BaseModel):
    article_id: int
    title: str
    url: str | None = None
    feed_title: str = ""
    published_at: str | None = None
    score: float


class SearchResponse(BaseModel):
    enabled: bool = True
    reason: str = ""
    hits: list[SearchHit] = []
    took_ms: int = 0


class EventItem(BaseModel):
    article_id: int
    title: str
    url: str | None = None
    feed_id: int
    feed_title: str = ""
    published_at: str


class EventGroupResponse(BaseModel):
    articles: list[EventItem]
    score: float


class EventsResponse(BaseModel):
    enabled: bool = True
    reason: str = ""
    groups: list[EventGroupResponse] = []


class TagResponse(BaseModel):
    tag: str
    count: int


class TimelineItemResponse(BaseModel):
    article_id: int
    title: str
    feed_title: str = ""
    published_at: str
    score: float = 0.0


class SettingsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # 阈值：小于等于 0 表示关闭聚合；不传则不改
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    # 聚合总开关，不传则不改
    enabled: bool | None = None


def _ctx(request: Request) -> tuple[Database, Clock, SecretBox]:
    return request.app.state.db, request.app.state.clock, request.app.state.secret_box


@router.get("/status")
async def search_status(request: Request, user: CurrentUser) -> dict[str, object]:
    db, _, box = _ctx(request)
    cfg, provider = await embedding_setup(db, box)
    enabled, threshold = await events.read_settings(db)
    return {
        "enabled": provider is not None,
        "reason": "" if provider is not None else DISABLED_REASON,
        "model": cfg.models.embedding,
        "event_grouping": enabled,
        "event_threshold": threshold,
        "indexed": await vectors.count_vectors(db, model=cfg.models.embedding),
    }


@router.get("")
async def semantic_search(
    request: Request,
    user: CurrentUser,
    q: str = Query(default="", max_length=500),
    limit: int = Query(default=20, ge=1, le=100),
    min_score: float = Query(default=vectors.DEFAULT_MIN_SIMILARITY, ge=-1.0, le=1.0),
) -> SearchResponse:
    query = q.strip()
    if not query:
        return SearchResponse(hits=[])

    db, _, box = _ctx(request)
    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return SearchResponse(enabled=False, reason=DISABLED_REASON)

    try:
        embedding = await query_vector(provider, query)
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"向量服务不可用：{exc}"
        ) from exc

    hits = await vectors.search(
        db,
        user_id=user.id,
        query_embedding=embedding,
        model=cfg.models.embedding,
        limit=limit,
        min_similarity=min_score,
    )
    if not hits:
        return SearchResponse(hits=[])

    # 补标题等信息：向量表只存 id 与向量，不该为检索复制一份文章元数据
    meta = await _load_meta(db, [hit.article_id for hit in hits])
    items: list[SearchHit] = []
    for hit in hits:
        info = meta.get(hit.article_id)
        if info is None:
            continue
        items.append(
            SearchHit(
                article_id=hit.article_id,
                title=info.title,
                url=info.url,
                feed_title=info.feed_title,
                published_at=info.published_at,
                score=round(hit.score, 4),
            )
        )
    return SearchResponse(hits=items)


@dataclass(frozen=True)
class _Meta:
    title: str
    url: str | None
    feed_title: str
    published_at: str


async def _load_meta(db: Database, article_ids: list[int]) -> dict[int, _Meta]:
    if not article_ids:
        return {}
    placeholders = ",".join("?" * len(article_ids))
    rows = await db.fetch_all(
        f"""
        SELECT a.id, a.title, a.url, a.published_at, f.title AS feed_title
        FROM articles a
        JOIN feeds f ON f.id = a.feed_id
        WHERE a.id IN ({placeholders})
        """,
        tuple(article_ids),
    )
    return {
        int(row["id"]): _Meta(
            title=str(row["title"] or ""),
            url=str(row["url"]) if row["url"] else None,
            feed_title=str(row["feed_title"] or ""),
            published_at=str(row["published_at"]),
        )
        for row in rows
    }


@router.get("/events")
async def event_groups(
    request: Request,
    user: CurrentUser,
    threshold: float | None = Query(default=None, ge=0.0, le=1.0),
    window_hours: int = Query(default=events.WINDOW_HOURS, ge=1, le=720),
) -> EventsResponse:
    """跨源事件聚合。`threshold=0` 或不开启时返回空列表。"""
    db, clock, box = _ctx(request)
    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return EventsResponse(enabled=False, reason=DISABLED_REASON)

    enabled, stored = await events.read_settings(db)
    if not enabled:
        return EventsResponse(enabled=False, reason="事件聚合已关闭")

    effective = stored if threshold is None else threshold
    groups = await events.group_events(
        db,
        user_id=user.id,
        model=cfg.models.embedding,
        now=clock.now(),
        threshold=effective,
        window_hours=window_hours,
    )
    return EventsResponse(
        groups=[
            EventGroupResponse(
                articles=[
                    EventItem(
                        article_id=item.article_id,
                        title=item.title,
                        url=item.url,
                        feed_id=item.feed_id,
                        feed_title=item.feed_title,
                        published_at=item.published_at.isoformat(),
                    )
                    for item in group.articles
                ],
                score=round(group.score, 4),
            )
            for group in groups
        ]
    )


@router.post("/settings")
async def update_settings(
    request: Request, payload: SettingsRequest, admin: AdminUser
) -> dict[str, object]:
    """调整事件聚合的开关与阈值。管理员通过 /api/admin/ai/config 改整体配置。"""
    db, _, _ = _ctx(request)
    patch: dict[str, object] = {}
    if payload.threshold is not None:
        patch[settings_schema.EVENT_SIMILARITY_THRESHOLD.key] = float(payload.threshold)
    if payload.enabled is not None:
        patch[settings_schema.EVENT_GROUPING_ENABLED.key] = bool(payload.enabled)
    try:
        await settings_schema.write(db, patch)
    except settings_schema.SettingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from None
    enabled, threshold = await events.read_settings(db)
    return {"event_grouping": enabled, "event_threshold": threshold}


@router.get("/articles/{article_id}/related")
async def article_related(
    request: Request,
    article_id: int,
    user: CurrentUser,
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, object]:
    db, _, box = _ctx(request)
    # 先校验文章可见性：不存在的文章应返回 404，而不是"AI 未配置"
    article = await article_for_user(db, user_id=user.id, article_id=article_id)
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")

    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return {"enabled": False, "reason": DISABLED_REASON, "items": []}

    hits = await vectors.similar_to_article(
        db, user_id=user.id, article_id=article_id, limit=limit
    )
    meta = await _load_meta(db, [hit.article_id for hit in hits])
    items = [
        {
            "article_id": hit.article_id,
            "title": meta[hit.article_id].title,
            "feed_title": meta[hit.article_id].feed_title,
            "published_at": meta[hit.article_id].published_at,
            "score": round(hit.score, 4),
        }
        for hit in hits
        if hit.article_id in meta
    ]
    return {"enabled": True, "items": items}


@router.get("/articles/{article_id}/timeline")
async def article_timeline(
    request: Request,
    article_id: int,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, object]:
    db, _, box = _ctx(request)
    article = await article_for_user(db, user_id=user.id, article_id=article_id)
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")

    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return {"enabled": False, "reason": DISABLED_REASON, "items": []}

    items = await related.timeline_for(
        db, user_id=user.id, article_id=article_id, limit=limit
    )
    return {
        "enabled": True,
        "items": [
            TimelineItemResponse(
                article_id=item.article_id,
                title=item.title,
                feed_title=item.feed_title,
                published_at=item.published_at.isoformat(),
                score=round(item.score, 4),
            ).model_dump()
            for item in items
        ],
    }


# ---- 标签 ----


@router.get("/tags")
async def list_tags(request: Request, user: CurrentUser) -> list[TagResponse]:
    db, _, _ = _ctx(request)
    rows = await enrich.list_tags(db, user_id=user.id)
    return [TagResponse(tag=tag, count=count) for tag, count in rows]


@router.delete("/tags/{article_id}/{tag}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tag(request: Request, article_id: int, tag: str, user: CurrentUser) -> None:
    db, _, _ = _ctx(request)
    article = await article_for_user(db, user_id=user.id, article_id=article_id)
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")
    if not await enrich.delete_tag(db, article_id=article_id, tag=tag):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="标签不存在")


@router.get("/entities/{entity_id}/timeline")
async def entity_timeline(
    request: Request,
    entity_id: int,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, object]]:
    db, _, _ = _ctx(request)
    return await enrich.entity_timeline(db, user_id=user.id, entity_id=entity_id, limit=limit)


class EntityItem(BaseModel):
    id: int
    name: str
    kind: str
    ignored: bool = False
    article_count: int = 0


class EntityIgnoreRequest(BaseModel):
    ignored: bool = True


class EntityMergeRequest(BaseModel):
    source_id: int
    target_id: int


@router.get("/entities")
async def list_entities(
    request: Request,
    user: CurrentUser,
    limit: int = Query(default=200, ge=1, le=500),
    include_ignored: bool = Query(default=False),
) -> list[EntityItem]:
    """追踪列表。默认不含已忽略的实体——忽略的本意就是让它从这里消失。"""
    db, _, _ = _ctx(request)
    rows = await enrich.list_entities(
        db, user_id=user.id, limit=limit, include_ignored=include_ignored
    )
    return [
        EntityItem(
            id=row.id,
            name=row.name,
            kind=row.kind,
            ignored=row.ignored,
            article_count=row.article_count,
        )
        for row in rows
    ]


@router.put("/entities/{entity_id}")
async def set_entity_ignored(
    request: Request,
    entity_id: int,
    payload: EntityIgnoreRequest,
    user: CurrentUser,
) -> EntityItem:
    """忽略/取消忽略。只影响是否出现在追踪列表，历史文章不动。"""
    db, _, _ = _ctx(request)
    if not await enrich.entity_exists(db, entity_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="实体不存在")
    if not await enrich.set_entity_ignored(db, entity_id=entity_id, ignored=payload.ignored):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="实体不存在")
    row = await db.fetch_one(
        "SELECT id, name, kind, ignored FROM entities WHERE id = ?", (entity_id,)
    )
    if row is None:  # 刚存在又消失，给一个统一的 404
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="实体不存在")
    return EntityItem(
        id=int(row["id"]),
        name=str(row["name"]),
        kind=str(row["kind"]),
        ignored=bool(row["ignored"]),
    )


@router.post("/entities/merge")
async def merge_entities(
    request: Request, payload: EntityMergeRequest, user: AdminUser
) -> dict[str, int]:
    """把重复实体合并到保留的那个。

    仅管理员可用：合并是全实例生效的（抽取后续都指向保留方），
    普通用户误合并会污染所有人的时间线。
    """
    db, _, _ = _ctx(request)
    if payload.source_id == payload.target_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="不能把实体合并到自己"
        )
    for entity_id in (payload.source_id, payload.target_id):
        if not await enrich.entity_exists(db, entity_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="实体不存在"
            )
    moved = await enrich.merge_entities(
        db, source_id=payload.source_id, target_id=payload.target_id
    )
    return {"moved": moved}


__all__ = ["router"]
