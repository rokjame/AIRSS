"""向量存储与余弦检索。

两个决定值得说明：

**为什么存 BLOB 而不是序列化成 JSON 数组**：1 万篇文章 × 1536 维的
JSON 文本约 60MB，解析要几百毫秒；`numpy.float32.tobytes()` 只要 6MB，
`np.frombuffer` 是零拷贝。检索路径上这点差别是 300ms 与 80ms 的差距。

**为什么暴力算而不是上索引**：个人实例的文章量在 10 万以内，一次
矩阵乘 `(N,1536) @ (1536,)` 在 numpy 里是 50–150ms。用 HNSW 之类的
近似索引要引入 C 扩展依赖、处理索引持久化与删除，收益在 10 万以下
并不明显，还牺牲了召回率。等真的撑不住再换——那时数据分布也清楚了。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 余弦相似度低于这个值基本无关。0.3 是经验值：同主题不同措辞通常在
# 0.5 以上，泛泛相关的在 0.3–0.4，其余基本是噪声。
DEFAULT_MIN_SIMILARITY = 0.3
DEFAULT_TOP_K = 20
MAX_TOP_K = 100


@dataclass(frozen=True)
class VectorRow:
    article_id: int
    embedding: np.ndarray
    model: str


@dataclass(frozen=True)
class Hit:
    article_id: int
    score: float


def to_blob(vector: list[float]) -> tuple[bytes, int]:
    """统一转 float32。float64 会占一倍空间，对余弦排序没有实际收益。"""
    array = np.asarray(vector, dtype=np.float32)
    return array.tobytes(), int(array.shape[0])


def from_blob(blob: bytes, dim: int) -> np.ndarray:
    array = np.frombuffer(blob, dtype=np.float32)
    # 先转成可写副本：frombuffer 返回只读视图，后续归一化会报错
    return array.astype(np.float32, copy=True).reshape(dim)


def normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        # 全零向量（模型抽风或空文本）不能归一化，返回原样让分数为 0
        return vector
    return vector / norm


def cosine_scores(matrix: np.ndarray, query: np.ndarray) -> np.ndarray:
    """批量余弦。先把两边都归一化，再点积。

    不做归一化而逐行算 `dot/(|a||b|)` 会让 numpy 退回 Python 循环。
    """
    if matrix.size == 0:
        return np.zeros(0, dtype=np.float32)
    query_norm = normalize(query.astype(np.float32))
    rows_norm = np.linalg.norm(matrix, axis=1, keepdims=True)
    rows_norm[rows_norm <= 1e-12] = 1.0
    return (matrix / rows_norm) @ query_norm


async def save_vector(
    db: Database,
    *,
    article_id: int,
    embedding: list[float],
    model: str,
    now: datetime,
) -> None:
    blob, dim = to_blob(embedding)
    await db.execute(
        """
        INSERT INTO article_vectors (article_id, embedding, dim, embedding_model, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(article_id) DO UPDATE SET
            embedding       = excluded.embedding,
            dim             = excluded.dim,
            embedding_model = excluded.embedding_model,
            created_at      = excluded.created_at
        """,
        (article_id, blob, dim, model, to_iso(now)),
    )


async def get_vector(db: Database, article_id: int) -> VectorRow | None:
    row = await db.fetch_one(
        "SELECT article_id, embedding, dim, embedding_model FROM article_vectors WHERE article_id = ?",
        (article_id,),
    )
    if row is None:
        return None
    return VectorRow(
        article_id=int(row["article_id"]),
        embedding=from_blob(bytes(row["embedding"]), int(row["dim"])),
        model=str(row["embedding_model"]),
    )


async def articles_missing_vectors(
    db: Database, *, model: str, limit: int = 200
) -> list[int]:
    """待补向量的文章。用于断点续跑：失败后重跑从缺口继续。"""
    rows = await db.fetch_all(
        """
        SELECT a.id
        FROM articles a
        LEFT JOIN article_vectors v ON v.article_id = a.id AND v.embedding_model = ?
        WHERE v.article_id IS NULL
        ORDER BY a.id DESC
        LIMIT ?
        """,
        (model, limit),
    )
    return [int(row["id"]) for row in rows]


async def count_vectors(db: Database, *, model: str = "") -> int:
    if model:
        row = await db.fetch_one(
            "SELECT COUNT(*) AS n FROM article_vectors WHERE embedding_model = ?", (model,)
        )
    else:
        row = await db.fetch_one("SELECT COUNT(*) AS n FROM article_vectors")
    return int(row["n"]) if row else 0


async def count_missing(db: Database, *, model: str) -> int:
    """还没建向量的文章数。供"重建索引"接口报告进度。"""
    row = await db.fetch_one(
        """
        SELECT COUNT(*) AS n
        FROM articles a
        LEFT JOIN article_vectors v ON v.article_id = a.id AND v.embedding_model = ?
        WHERE v.article_id IS NULL
        """,
        (model,),
    )
    return int(row["n"]) if row else 0


async def invalidate_other_models(db: Database, *, keep: str) -> int:
    """换模型后清掉旧向量。

    不保留"旧模型还能用"的可能性：不同模型的向量空间不可比，
    混着算出的相似度看起来有数但毫无意义，比没有更危险。
    """
    return await db.run_write(_delete_other_models_sync, keep)


def _delete_other_models_sync(conn: sqlite3.Connection, keep: str) -> int:
    cursor = conn.execute("DELETE FROM article_vectors WHERE embedding_model != ?", (keep,))
    return max(0, cursor.rowcount)


def _visible_rows_sync(
    conn: sqlite3.Connection, user_id: int, model: str
) -> tuple[list[int], np.ndarray]:
    """取该用户可见文章的向量。

    可见性条件写在 SQL 里，不是取回来再过滤——后者会让别人的私有内容
    短暂进入进程内存，也白白消耗了计算。
    """
    rows = conn.execute(
        """
        SELECT v.article_id, v.embedding, v.dim
        FROM article_vectors v
        JOIN articles a ON a.id = v.article_id
        JOIN feeds f ON f.id = a.feed_id
        JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE v.embedding_model = ?
          AND (f.visibility = 'public' OR f.owner_id = ?)
        """,
        (user_id, model, user_id),
    ).fetchall()

    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)

    dim = int(rows[0]["dim"])
    # 维度不一致说明库里混了别的模型，跳过它们而不是让 reshape 炸掉
    ids: list[int] = []
    vectors: list[np.ndarray] = []
    for row in rows:
        if int(row["dim"]) != dim:
            continue
        ids.append(int(row["article_id"]))
        vectors.append(from_blob(bytes(row["embedding"]), dim))

    if not vectors:
        return [], np.zeros((0, 0), dtype=np.float32)
    return ids, np.vstack(vectors)


async def search(
    db: Database,
    *,
    user_id: int,
    query_embedding: list[float],
    model: str,
    limit: int = DEFAULT_TOP_K,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[Hit]:
    """按语义检索该用户可访问的文章。"""
    top_k = max(1, min(limit, MAX_TOP_K))
    ids, matrix = await db.run_read_conn(_visible_rows_sync, user_id, model)
    if not ids:
        return []

    if matrix.shape[1] != len(query_embedding):
        log.warning(
            "查询向量维度 %d 与库中 %d 不一致，可能换了模型但没重建",
            len(query_embedding),
            matrix.shape[1],
        )
        return []

    scores = cosine_scores(matrix, np.asarray(query_embedding, dtype=np.float32))
    # argpartition 是 O(n)，全排序是 O(n log n)。取前 k 只要前者
    k = min(top_k, len(scores))
    candidates = np.argpartition(-scores, k - 1)[:k]
    ordered = candidates[np.argsort(-scores[candidates])]

    return [
        Hit(article_id=ids[int(index)], score=float(scores[int(index)]))
        for index in ordered
        if float(scores[int(index)]) >= min_similarity
    ]


async def similar_to_article(
    db: Database,
    *,
    user_id: int,
    article_id: int,
    limit: int = 10,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[Hit]:
    """找与某篇相似的其他文章。用于"相关内容"与事件聚合。"""
    source = await get_vector(db, article_id)
    if source is None:
        return []

    hits = await search(
        db,
        user_id=user_id,
        query_embedding=source.embedding.tolist(),
        model=source.model,
        limit=limit + 1,
        min_similarity=min_similarity,
    )
    return [hit for hit in hits if hit.article_id != article_id][:limit]


def group_by_similarity(
    hits: list[Hit], *, threshold: float
) -> list[list[Hit]]:
    """把相似度足够高的命中并成一组（单链接聚类）。

    只做最简单的一步：以得分最高的为种子，把与它相似度超过阈值
    的收进来。多轮合并会让"两篇都跟我像、但它们彼此不像"的文章
    莫名其妙被归到一起，用户的感受是"这俩有什么关系"。
    """
    groups: list[list[Hit]] = []
    used: set[int] = set()
    for hit in hits:
        if hit.article_id in used:
            continue
        group = [hit]
        used.add(hit.article_id)
        for other in hits:
            if other.article_id in used:
                continue
            if other.score >= threshold:
                group.append(other)
                used.add(other.article_id)
        groups.append(group)
    return groups


__all__ = [
    "DEFAULT_MIN_SIMILARITY",
    "DEFAULT_TOP_K",
    "MAX_TOP_K",
    "Hit",
    "VectorRow",
    "articles_missing_vectors",
    "cosine_scores",
    "count_missing",
    "count_vectors",
    "from_blob",
    "get_vector",
    "group_by_similarity",
    "invalidate_other_models",
    "normalize",
    "save_vector",
    "search",
    "similar_to_article",
    "to_blob",
]
