"""知识库片段向量化与检索。

与文章检索共用同一套向量表示，但**不复用同一张表**：`article_vectors`
的 `article_id` 是主键且外键指向 `articles`，把文档片段塞进去会破坏外键。
所以片段向量存在 `document_chunks.embedding` 列里，算法完全一致
（float32 BLOB + 归一化后矩阵乘）。

检索同样**强制按用户过滤**：SQL 里 `JOIN documents d ON ... WHERE d.user_id = ?`，
不接受"取回来再过滤"——那会把别人的片段读进内存，并且一旦哪天忘了过滤
就是数据泄露。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from airss.ai.types import ProviderError
from airss.search import vectors
from airss.store.db import Database

log = logging.getLogger(__name__)

EMBED_BATCH = 16
DEFAULT_TOP_K = 8
MAX_TOP_K = 30
DEFAULT_MIN_SIMILARITY = 0.25


@dataclass(frozen=True)
class ChunkHit:
    document_id: int
    document_title: str
    source_type: str
    article_id: int | None
    chunk_id: int
    seq: int
    text: str
    score: float


@dataclass(frozen=True)
class EmbedChunkResult:
    embedded: int
    failed: int
    reason: str = ""


async def embed_chunks(
    db: Database,
    provider: object,
    *,
    document_id: int,
    model: str,
    now: datetime,
) -> EmbedChunkResult:
    """给某份文档的所有片段算向量。逐批提交，失败不抛。"""
    _ = now  # 时间戳由 SQL 生成，保留参数便于将来记录耗时
    rows = await db.fetch_all(
        "SELECT id, text FROM document_chunks"
        " WHERE document_id = ? AND (embedding IS NULL OR embedding_model != ?)"
        " ORDER BY seq",
        (document_id, model),
    )
    if not rows:
        return EmbedChunkResult(embedded=0, failed=0)

    embedded = 0
    failed = 0
    items = [(int(row["id"]), str(row["text"])) for row in rows]
    for start in range(0, len(items), EMBED_BATCH):
        batch = items[start : start + EMBED_BATCH]
        try:
            result = await provider.embed([text for _, text in batch])  # type: ignore[attr-defined]
        except ProviderError as exc:
            log.warning("片段向量生成失败（%d 片）：%s", len(batch), exc)
            failed += len(batch)
            continue
        except Exception:  # noqa: BLE001 - 一条坏数据不该毁掉整份文档
            log.exception("片段向量生成出现意外错误（%d 片）", len(batch))
            failed += len(batch)
            continue

        if len(result) != len(batch):
            log.warning("片段向量数量不匹配：请求 %d，返回 %d", len(batch), len(result))
            failed += len(batch)
            continue

        pairs = [
            (vectors.to_blob(vector)[0], vectors.to_blob(vector)[1], model, chunk_id)
            for (chunk_id, _), vector in zip(batch, result)
        ]
        await db.execute_many(
            "UPDATE document_chunks SET embedding = ?, embedding_model = ?"
            " WHERE id = ?",
            [(blob, model_name, chunk_id) for blob, _dim, model_name, chunk_id in pairs],
        )
        embedded += len(batch)

    return EmbedChunkResult(embedded=embedded, failed=failed)


async def chunks_missing_vectors(
    db: Database, *, user_id: int, model: str, limit: int = 50
) -> list[int]:
    rows = await db.fetch_all(
        """
        SELECT c.id
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE d.user_id = ?
          AND (c.embedding IS NULL OR c.embedding_model != ?)
        ORDER BY c.document_id, c.seq
        LIMIT ?
        """,
        (user_id, model, limit),
    )
    return [int(row["id"]) for row in rows]


def _load_user_matrix_sync(
    conn: sqlite3.Connection, user_id: int, model: str
) -> tuple[list[int], np.ndarray]:
    """取该用户全部片段向量。过滤条件在 SQL 里。"""
    rows = conn.execute(
        """
        SELECT c.id, c.embedding
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE d.user_id = ? AND c.embedding IS NOT NULL AND c.embedding_model = ?
        """,
        (user_id, model),
    ).fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)

    ids: list[int] = []
    arrays: list[np.ndarray] = []
    dim: int | None = None
    for row in rows:
        blob = bytes(row["embedding"])
        length = len(blob) // 4
        if dim is None:
            dim = length
        elif length != dim:
            # 混了不同维度说明换过模型却没清干净，跳过这些行
            continue
        ids.append(int(row["id"]))
        arrays.append(vectors.from_blob(blob, length))
    if not arrays:
        return [], np.zeros((0, 0), dtype=np.float32)
    return ids, np.vstack(arrays)


async def invalidate_chunks(db: Database, *, keep_model: str) -> int:
    """清掉属于旧模型的片段向量。

    与文章向量一起在换模型时调用。不删片段本身，只把 `embedding` 置空，
    这样它们会被 `chunks_missing_vectors` 重新选中重建。两套向量共用同一个
    模型，必须一起失效——否则会出现"文章检索能用但知识库搜不出"的半损坏状态。
    """
    return await db.run_write(_invalidate_chunks_sync, keep_model)


def _invalidate_chunks_sync(conn: sqlite3.Connection, keep_model: str) -> int:
    cursor = conn.execute(
        """
        UPDATE document_chunks
        SET embedding = NULL, embedding_model = NULL
        WHERE embedding IS NOT NULL AND COALESCE(embedding_model, '') != ?
        """,
        (keep_model,),
    )
    return max(0, cursor.rowcount)


async def search_chunks(
    db: Database,
    *,
    user_id: int,
    query_embedding: list[float],
    model: str,
    limit: int = DEFAULT_TOP_K,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[ChunkHit]:
    """在该用户的全部片段里做向量检索。**不调用生成模型。**"""
    top_k = max(1, min(limit, MAX_TOP_K))
    ids, matrix = await db.run_read_conn(_load_user_matrix_sync, user_id, model)
    if not ids:
        return []
    if matrix.shape[1] != len(query_embedding):
        log.warning(
            "知识库查询向量维度 %d 与库中 %d 不一致，可能换了模型但没重建",
            len(query_embedding),
            matrix.shape[1],
        )
        return []

    scores = vectors.cosine_scores(matrix, np.asarray(query_embedding, dtype=np.float32))
    k = min(top_k, len(scores))
    candidates = np.argpartition(-scores, k - 1)[:k]
    ordered = candidates[np.argsort(-scores[candidates])]

    picked = [
        (ids[int(index)], float(scores[int(index)]))
        for index in ordered
        if float(scores[int(index)]) >= min_similarity
    ]
    if not picked:
        return []
    return await _hydrate(db, user_id=user_id, picked=picked)


async def _hydrate(
    db: Database, *, user_id: int, picked: list[tuple[int, float]]
) -> list[ChunkHit]:
    if not picked:
        return []
    placeholders = ",".join("?" * len(picked))
    rows = await db.fetch_all(
        f"""
        SELECT c.id, c.seq, c.text, d.id AS document_id, d.title, d.source_type, d.article_id
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.id IN ({placeholders}) AND d.user_id = ?
        """,
        (*[chunk_id for chunk_id, _ in picked], user_id),
    )
    info = {int(row["id"]): row for row in rows}
    hits: list[ChunkHit] = []
    for chunk_id, score in picked:
        row = info.get(chunk_id)
        if row is None:
            # 检索后到回表前被删除，跳过而不是报错
            continue
        hits.append(
            ChunkHit(
                document_id=int(row["document_id"]),
                document_title=str(row["title"]),
                source_type=str(row["source_type"]),
                article_id=int(row["article_id"]) if row["article_id"] is not None else None,
                chunk_id=chunk_id,
                seq=int(row["seq"]),
                text=str(row["text"]),
                score=score,
            )
        )
    return hits


def context_for(hits: list[ChunkHit], *, max_chars: int = 6000) -> str:
    """把命中片段拼成给模型的上下文，逐条编号。

    编号与 `hits` 的下标一致（从 1 开始），回答里的引用直接映射回
    `hits[index-1]`，前端就能定位到具体文档与片段。
    """
    blocks: list[str] = []
    used = 0
    for index, hit in enumerate(hits, start=1):
        block = f"[{index}] 《{hit.document_title}》\n{hit.text}"
        if blocks and used + len(block) > max_chars:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


__all__ = [
    "ChunkHit",
    "DEFAULT_MIN_SIMILARITY",
    "DEFAULT_TOP_K",
    "EMBED_BATCH",
    "EmbedChunkResult",
    "MAX_TOP_K",
    "chunks_missing_vectors",
    "context_for",
    "embed_chunks",
    "invalidate_chunks",
    "search_chunks",
]
