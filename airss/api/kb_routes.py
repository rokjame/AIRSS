"""知识库接口：文档管理、检索与问答。

三条边界：

1. **仅检索模式是真的**。`/search` 只做向量检索，不调用生成模型——用户
   想找"哪份文档提过这件事"时不该付一次对话的钱。
2. **问答必须标注来源**。回答里的 `[N]` 编号映射到返回的 `citations`，
   每条带文档标题、片段序号与原文，前端据此跳转。
3. **隔离靠 SQL**。每个查询都把 `user_id` 写进 WHERE，管理员也不例外。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict

from airss.ai import service as ai_service
from airss.ai.citations import cited_indices
from airss.ai.crypto import SecretBox
from airss.ai.prompts import KB_QA
from airss.ai.skills import apply_skill_prompt, get_skill
from airss.ai.types import FEATURE_CHAT, FEATURE_EMBEDDING, ProviderError
from airss.ai.usage import BudgetExceeded
from airss.api.embeddings import embedding_setup, query_vector
from airss.api.sse import error_event, named_event, stream_response
from airss.auth.http import CurrentUser
from airss.kb import chunk as kb_chunk
from airss.kb import search as kb_search
from airss.kb import store as kb_store
from airss.kb.extract import ExtractError, check_upload, extract_text
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kb", tags=["knowledge-base"])

NOT_CONFIGURED = "本实例还没有配置向量模型，知识库检索与问答不可用。"


class DocumentItem(BaseModel):
    id: int
    title: str
    source_type: str
    origin: str | None = None
    reason: str
    article_id: int | None = None
    byte_size: int = 0
    created_at: str
    chunk_count: int = 0

    @classmethod
    def from_document(cls, doc: kb_store.Document, *, chunk_count: int = 0) -> DocumentItem:
        return cls(
            id=doc.id,
            title=doc.title,
            source_type=doc.source_type,
            origin=doc.origin,
            reason=doc.reason,
            article_id=doc.article_id,
            byte_size=doc.byte_size,
            created_at=doc.created_at,
            chunk_count=chunk_count,
        )


class DocumentListResponse(BaseModel):
    enabled: bool = True
    reason: str = ""
    documents: list[DocumentItem] = []
    total: int = 0
    capacity: int = kb_store.MAX_DOCUMENTS_PER_USER
    chunks: int = 0


class UploadResponse(BaseModel):
    document: DocumentItem
    chunks: int = 0
    embedded: int = 0
    # 向量失败不影响文档可用——检索会暂时漏掉它，重建后恢复
    embed_reason: str = ""


class AddArticleRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    article_id: int


class DeleteResponse(BaseModel):
    deleted: bool = False


class ChunkHitItem(BaseModel):
    document_id: int
    document_title: str
    source_type: str
    article_id: int | None = None
    chunk_id: int
    seq: int
    text: str
    score: float


class SearchResponse(BaseModel):
    enabled: bool = True
    reason: str = ""
    hits: list[ChunkHitItem] = []


class CitationItem(BaseModel):
    index: int
    document_id: int
    document_title: str
    article_id: int | None = None
    chunk_id: int
    seq: int
    text: str


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = ""
    history: list[dict[str, str]] = []
    limit: int = kb_search.DEFAULT_TOP_K
    skill: str = ""
    model: str = ""


class AskResponse(BaseModel):
    enabled: bool = True
    reason: str = ""
    answer: str = ""
    model: str = ""
    citations: list[CitationItem] = []


def _ctx(request: Request) -> tuple[Database, Clock, SecretBox]:
    return request.app.state.db, request.app.state.clock, request.app.state.secret_box


async def _service(db: Database, clock: Clock, box: SecretBox) -> ai_service.AiService:
    return await ai_service.service_for(db, box, now=clock.now())


async def _document_or_404(db: Database, *, user_id: int, document_id: int) -> kb_store.Document:
    doc = await kb_store.get_document(db, user_id=user_id, document_id=document_id)
    if doc is None:
        # 别人的文档与不存在的文档返回同一个 404，不泄露存在性
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文档不存在")
    return doc


@router.get("/documents")
async def list_documents(request: Request, user: CurrentUser) -> DocumentListResponse:
    db, _, box = _ctx(request)
    cfg, provider = await embedding_setup(db, box)
    docs = await kb_store.list_documents(db, user_id=user.id)
    counts = await _chunk_counts(db, user_id=user.id)
    return DocumentListResponse(
        enabled=provider is not None,
        reason="" if provider is not None else NOT_CONFIGURED,
        documents=[
            DocumentItem.from_document(doc, chunk_count=counts.get(doc.id, 0))
            for doc in docs
        ],
        total=await kb_store.count_documents(db, user_id=user.id),
        chunks=await kb_store.count_chunks(db, user_id=user.id),
        capacity=kb_store.MAX_DOCUMENTS_PER_USER,
    )


async def _chunk_counts(db: Database, *, user_id: int) -> dict[int, int]:
    rows = await db.fetch_all(
        """
        SELECT c.document_id AS document_id, COUNT(*) AS n
        FROM document_chunks c JOIN documents d ON d.id = c.document_id
        WHERE d.user_id = ?
        GROUP BY c.document_id
        """,
        (user_id,),
    )
    return {int(row["document_id"]): int(row["n"]) for row in rows}


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request, user: CurrentUser, file: UploadFile
) -> UploadResponse:
    """上传文档：校验 → 解析 → 切分 → 入库 → 向量化。

    解析在子进程里跑并带超时（`kb/extract.py`），坏文件不会拖住事件循环。
    """
    db, clock, box = _ctx(request)
    data = await file.read()
    filename = file.filename or ""

    try:
        suffix = check_upload(filename, data)
        text = extract_text(filename, data)
    except ExtractError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    _ = suffix

    try:
        document = await kb_store.create_document(
            db,
            user_id=user.id,
            title=filename.rsplit(".", 1)[0] if filename else "",
            source_type=kb_store.SOURCE_UPLOAD,
            reason=kb_store.REASON_EXPLICIT,
            now=clock.now(),
            origin=filename,
            byte_size=len(data),
        )
    except kb_store.KbError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc

    specs = kb_chunk.split_text(text)
    await kb_store.save_chunks(
        db,
        document_id=document.id,
        chunks=[(index, spec.text, spec.token_count) for index, spec in enumerate(specs)],
    )

    embedded, reason = await _embed_document(db, box, document.id)
    return UploadResponse(
        document=DocumentItem.from_document(document, chunk_count=len(specs)),
        chunks=len(specs),
        embedded=embedded,
        embed_reason=reason,
    )


async def _embed_document(db: Database, box: SecretBox, document_id: int) -> tuple[int, str]:
    """给文档片段算向量。失败只返回原因，不让上传失败。"""
    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return 0, NOT_CONFIGURED if not cfg.supports_embeddings else "向量服务不可用"
    model = cfg.models.for_feature(FEATURE_EMBEDDING)
    result = await kb_search.embed_chunks(
        db, provider, document_id=document_id, model=model, now=_now()
    )
    if result.failed:
        return result.embedded, f"{result.failed} 个片段向量生成失败，可在检索前重建"
    return result.embedded, ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


@router.post("/documents/from-article", status_code=status.HTTP_201_CREATED)
async def add_article_document(
    request: Request, payload: AddArticleRequest, user: CurrentUser
) -> DocumentItem:
    """把文章显式加入知识库。复用收藏那套 `add_article`：已存在则不重复建。

    正文不复制，只存 `article_id` 引用——文章更新后检索命中的内容随之更新。
    """
    db, clock, box = _ctx(request)
    from airss.reader import articles as article_store

    article = await article_store.article_for_user(
        db, user_id=user.id, article_id=payload.article_id
    )
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")

    try:
        document = await kb_store.add_article(
            db,
            user_id=user.id,
            article_id=article.id,
            title=article.title,
            reason=kb_store.REASON_EXPLICIT,
            now=clock.now(),
        )
    except kb_store.KbError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    chunked = await _chunk_article(db, document.id, article.id)
    await _embed_document(db, box, document.id)
    return DocumentItem.from_document(document, chunk_count=chunked)


async def _chunk_article(db: Database, document_id: int, article_id: int) -> int:
    """把文章正文切成片段写进知识库。

    只在还没有片段时执行：文章型条目的内容来自 article_contents，
    重复添加不该产生重复片段。正文可能还没补抓，那就先留空，
    下次检索前由 `rebuild` 补齐。
    """
    existing = await kb_store.list_chunks(db, document_id=document_id)
    if existing:
        return len(existing)

    from airss.feed import content as feed_content

    stored = await feed_content.get_content(db, article_id)
    text = ""
    if stored:
        text = str(stored.get("text") or "")
        if not text and stored.get("html"):
            text = str(stored["html"])
    if not text.strip():
        return 0

    specs = kb_chunk.split_text(text)
    await kb_store.save_chunks(
        db,
        document_id=document_id,
        chunks=[(index, spec.text, spec.token_count) for index, spec in enumerate(specs)],
    )
    return len(specs)


@router.delete("/documents/{document_id}")
async def delete_document(
    request: Request, document_id: int, user: CurrentUser
) -> DeleteResponse:
    """删除文档。片段随外键级联清掉，之后不可再被检索命中。"""
    db, _, _ = _ctx(request)
    await _document_or_404(db, user_id=user.id, document_id=document_id)
    deleted = await kb_store.delete_document(db, user_id=user.id, document_id=document_id)
    return DeleteResponse(deleted=deleted)


@router.get("/documents/{document_id}/chunks")
async def document_chunks(
    request: Request, document_id: int, user: CurrentUser
) -> list[dict[str, object]]:
    """片段列表，供"跳到原文位置"使用。"""
    db, _, _ = _ctx(request)
    await _document_or_404(db, user_id=user.id, document_id=document_id)
    rows = await kb_store.list_chunks(db, document_id=document_id)
    return [
        {
            "id": row.id,
            "seq": row.seq,
            "text": row.text,
            "token_count": row.token_count,
            "embedded": row.embedding is not None,
        }
        for row in rows
    ]


@router.get("/search")
async def search_knowledge(
    request: Request,
    user: CurrentUser,
    q: str = Query(default="", max_length=2000),
    limit: int = Query(default=kb_search.DEFAULT_TOP_K),
    min_similarity: float = Query(default=kb_search.DEFAULT_MIN_SIMILARITY),
) -> SearchResponse:
    """**仅检索**：返回片段与分数，不调用生成模型。"""
    db, _, box = _ctx(request)
    keyword = q.strip()
    if not keyword:
        return SearchResponse(hits=[])

    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return SearchResponse(enabled=False, reason=NOT_CONFIGURED, hits=[])

    try:
        vector = await query_vector(provider, keyword)
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc

    hits = await kb_search.search_chunks(
        db,
        user_id=user.id,
        query_embedding=vector,
        model=cfg.models.for_feature(FEATURE_EMBEDDING),
        limit=limit,
        min_similarity=min_similarity,
    )
    return SearchResponse(
        hits=[
            ChunkHitItem(
                document_id=hit.document_id,
                document_title=hit.document_title,
                source_type=hit.source_type,
                article_id=hit.article_id,
                chunk_id=hit.chunk_id,
                seq=hit.seq,
                text=hit.text,
                score=round(hit.score, 4),
            )
            for hit in hits
        ]
    )


def _build_kb_citations(
    answer: str, hits: list[kb_search.ChunkHit]
) -> list[CitationItem]:
    by_index = {index + 1: hit for index, hit in enumerate(hits)}
    return [
        CitationItem(
            index=index,
            document_id=hit.document_id,
            document_title=hit.document_title,
            article_id=hit.article_id,
            chunk_id=hit.chunk_id,
            seq=hit.seq,
            text=hit.text,
        )
        for index in cited_indices(answer)
        if (hit := by_index.get(index)) is not None
    ]


@router.post("/ask")
async def ask_knowledge(request: Request, payload: AskRequest, user: CurrentUser) -> AskResponse:
    """跨文档问答。检索 → 拼上下文 → 生成，回答带可跳转的引用。"""
    db, clock, box = _ctx(request)

    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先输入问题")

    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return AskResponse(enabled=False, reason=NOT_CONFIGURED)

    try:
        vector = await query_vector(provider, question)
    except ProviderError as exc:
        return AskResponse(enabled=True, reason=str(exc))

    hits = await kb_search.search_chunks(
        db,
        user_id=user.id,
        query_embedding=vector,
        model=cfg.models.for_feature(FEATURE_EMBEDDING),
        limit=payload.limit,
    )
    if not hits:
        # 没有命中就不必再看生成服务是否可用，也就不会产生任何模型调用
        return AskResponse(
            enabled=True,
            answer="知识库里没有找到与这个问题相关的内容。可以先上传相关资料，或换一种问法。",
        )

    service = await _service(db, clock, box)
    if not service.configured:
        return AskResponse(enabled=False, reason=NOT_CONFIGURED)

    try:
        _, resolved_model = service.resolve_model(FEATURE_CHAT, model=payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    context = kb_search.context_for(hits)
    prompt = apply_skill_prompt(KB_QA, payload.skill)
    try:
        result = await service.run(
            feature=FEATURE_CHAT,
            prompt=prompt,
            values={
                "context": context,
                "history": _render_history(payload.history),
                "question": question,
            },
            cache_content=None,
            model=payload.model,
        )
    except (BudgetExceeded, ProviderError) as exc:
        return AskResponse(enabled=True, reason=str(exc))

    return AskResponse(
        enabled=True,
        answer=result.text,
        model=result.model or resolved_model,
        citations=_build_kb_citations(result.text, hits),
    )


@router.post("/ask/stream")
async def ask_knowledge_stream(
    request: Request, payload: AskRequest, user: CurrentUser
):
    """知识库流式问答：先向量检索，再流式输出 Markdown 回答并附带来源引用。"""
    db, clock, box = _ctx(request)

    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先输入问题")

    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)

    service = await _service(db, clock, box)
    if not service.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="本实例还没有配置 AI 对话模型，请先在设置中完善。",
        )

    try:
        _, resolved_model = service.resolve_model(FEATURE_CHAT, model=payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    skill_spec = get_skill(payload.skill)
    prompt = apply_skill_prompt(KB_QA, payload.skill)

    async def generate():
        yield named_event(
            json.dumps(
                {"model": resolved_model, "skill": skill_spec.id if skill_spec else ""},
                ensure_ascii=False,
            ),
            "meta",
        )
        try:
            vector = await query_vector(provider, question)
        except ProviderError as exc:
            yield error_event(str(exc))
            return

        hits = await kb_search.search_chunks(
            db,
            user_id=user.id,
            query_embedding=vector,
            model=cfg.models.for_feature(FEATURE_EMBEDDING),
            limit=payload.limit,
        )
        if not hits:
            yield "知识库里没有找到与这个问题相关的内容。可以先上传相关资料，或换一种问法。"
            return

        context = kb_search.context_for(hits)
        answer: list[str] = []
        try:
            async for piece in service.stream(
                feature=FEATURE_CHAT,
                prompt=prompt,
                values={
                    "context": context,
                    "history": _render_history(payload.history),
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
            log.exception("知识库流式问答失败")
            yield error_event("回答时出错，请稍后重试")
            return

        citations = [item.model_dump() for item in _build_kb_citations("".join(answer), hits)]
        if citations:
            yield named_event(json.dumps({"citations": citations}, ensure_ascii=False), "citations")

    return stream_response(generate())


def _render_history(history: list[dict[str, str]]) -> str:
    lines: list[str] = []
    for turn in history[-12:]:
        role = "用户" if turn.get("role") == "user" else "助手"
        content = str(turn.get("content") or "").strip()
        if content:
            lines.append(f"{role}：{content}")
    return "\n".join(lines) if lines else "（无）"


class RebuildResponse(BaseModel):
    embedded: int = 0
    failed: int = 0
    reason: str = ""


@router.post("/rebuild")
async def rebuild_vectors(request: Request, user: CurrentUser) -> RebuildResponse:
    """给缺失向量或换过模型的片段补算。上传时向量失败就靠它恢复。"""
    db, _, box = _ctx(request)
    cfg, provider = await embedding_setup(db, box)
    if provider is None:
        return RebuildResponse(reason=NOT_CONFIGURED)

    model = cfg.models.for_feature(FEATURE_EMBEDDING)
    total = 0
    failed = 0
    seen: set[int] = set()
    while True:
        pending = await kb_search.chunks_missing_vectors(
            db, user_id=user.id, model=model, limit=200
        )
        fresh = [chunk_id for chunk_id in pending if chunk_id not in seen]
        if not fresh:
            break
        seen.update(fresh)
        document_ids = await _documents_of_chunks(db, user_id=user.id, chunk_ids=fresh)
        for document_id in document_ids:
            result = await kb_search.embed_chunks(
                db, provider, document_id=document_id, model=model, now=_now()
            )
            total += result.embedded
            failed += result.failed
    return RebuildResponse(embedded=total, failed=failed)


async def _documents_of_chunks(
    db: Database, *, user_id: int, chunk_ids: list[int]
) -> list[int]:
    placeholders = ",".join("?" * len(chunk_ids))
    rows = await db.fetch_all(
        f"""
        SELECT DISTINCT c.document_id AS document_id
        FROM document_chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.id IN ({placeholders}) AND d.user_id = ?
        """,
        (*chunk_ids, user_id),
    )
    return [int(row["document_id"]) for row in rows]


__all__ = ["router"]
