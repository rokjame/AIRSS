"""知识库存储。

## 两种来源必须区分

`documents.reason` 只有两个取值，它们决定了"用户收回授权时怎么办"：

- `favorite`：因为用户收藏了这篇文章而自动入库。取消收藏意味着
  "这篇不值得留了"，记录随之删除——否则用户会发现自己取消收藏过
  的东西还在被问答引用。
- `explicit`：用户明确点了"加入知识库"。这是独立动作，取消收藏
  不该把这条也带走；只有用户自己再点一次"移出"才删。

同一条记录只会是其中之一。用户收藏后又显式加入，升级为 `explicit`
——这是更强的意图，覆盖弱意图。

## 文章型条目只存引用

`source_type='article'` 的行只有 `article_id`，不复制正文。检索命中
后从 `article_contents` 取。好处是文章正文更新时知识库同步更新，
也不会出现"知识库里的版本和阅读器里的版本不一致"。
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

SOURCE_UPLOAD = "upload"
SOURCE_NOTE = "note"
SOURCE_ARTICLE = "article"
REASON_FAVORITE = "favorite"
REASON_EXPLICIT = "explicit"

# 每用户容量上限。按条数而不是字节：条数对用户是可理解的，
# 而且真正占空间的是向量（每片段 6KB），字节数还得额外统计。
MAX_DOCUMENTS_PER_USER = 500
MAX_TITLE_LENGTH = 200


class KbError(ValueError):
    """面向用户的知识库错误。"""


@dataclass(frozen=True)
class Document:
    id: int
    user_id: int
    title: str
    source_type: str
    origin: str | None
    reason: str
    article_id: int | None
    byte_size: int
    created_at: str

    @property
    def is_article(self) -> bool:
        return self.source_type == SOURCE_ARTICLE


@dataclass(frozen=True)
class ChunkRow:
    id: int
    document_id: int
    seq: int
    text: str
    token_count: int
    embedding: bytes | None
    embedding_model: str | None


_DOC_COLUMNS = (
    "id, user_id, title, source_type, origin, reason, article_id, byte_size, created_at"
)


def _row_to_document(row: sqlite3.Row) -> Document:
    return Document(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        title=str(row["title"]),
        source_type=str(row["source_type"]),
        origin=str(row["origin"]) if row["origin"] else None,
        reason=str(row["reason"]),
        article_id=int(row["article_id"]) if row["article_id"] is not None else None,
        byte_size=int(row["byte_size"]),
        created_at=str(row["created_at"]),
    )


def _clean_title(title: str, fallback: str = "未命名文档") -> str:
    cleaned = " ".join(title.split()).strip()
    if not cleaned:
        cleaned = fallback
    return cleaned[:MAX_TITLE_LENGTH]


async def count_documents(db: Database, *, user_id: int) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM documents WHERE user_id = ?", (user_id,)
    )
    return int(row["n"]) if row else 0


async def get_document(
    db: Database, *, user_id: int, document_id: int
) -> Document | None:
    """按用户取文档。别人的文档连存在性都不该暴露，所以 user_id 是必填。"""
    row = await db.fetch_one(
        f"SELECT {_DOC_COLUMNS} FROM documents WHERE id = ? AND user_id = ?",
        (document_id, user_id),
    )
    return _row_to_document(row) if row else None


async def list_documents(
    db: Database, *, user_id: int, limit: int = 100
) -> list[Document]:
    rows = await db.fetch_all(
        f"SELECT {_DOC_COLUMNS} FROM documents WHERE user_id = ?"
        " ORDER BY created_at DESC, id DESC LIMIT ?",
        (user_id, max(1, min(limit, MAX_DOCUMENTS_PER_USER))),
    )
    return [_row_to_document(row) for row in rows]


def _check_capacity_sync(conn: sqlite3.Connection, user_id: int) -> None:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM documents WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row is not None and int(row["n"]) >= MAX_DOCUMENTS_PER_USER:
        raise KbError(
            f"知识库已达 {MAX_DOCUMENTS_PER_USER} 份上限，请先删除一些文档再上传"
        )


async def create_document(
    db: Database,
    *,
    user_id: int,
    title: str,
    source_type: str,
    reason: str,
    now: datetime,
    origin: str | None = None,
    article_id: int | None = None,
    byte_size: int = 0,
) -> Document:
    """新建文档记录。容量检查与插入同一事务，避免并发上传绕过上限。"""

    def _sync(conn: sqlite3.Connection) -> int:
        _check_capacity_sync(conn, user_id)
        row = conn.execute(
            """
            INSERT INTO documents
                (user_id, title, source_type, origin, reason, article_id, byte_size, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING id
            """,
            (
                user_id,
                _clean_title(title),
                source_type,
                origin,
                reason,
                article_id,
                byte_size,
                to_iso(now),
            ),
        ).fetchone()
        if row is None:
            raise RuntimeError("插入文档后没有拿到 id")
        return int(row["id"])

    document_id = await db.run_write(_sync)
    created = await get_document(db, user_id=user_id, document_id=document_id)
    if created is None:
        raise RuntimeError("文档创建后读取失败")
    return created


async def add_article(
    db: Database,
    *,
    user_id: int,
    article_id: int,
    title: str,
    reason: str,
    now: datetime,
) -> Document:
    """把文章加入知识库。重复加入时按"更强意图"合并来源。

    已存在时返回原记录，不报错——用户重复点"加入"是常见操作，
    报错只会让人以为哪里坏了。
    """

    def _sync(conn: sqlite3.Connection) -> int:
        existing = conn.execute(
            "SELECT id, reason FROM documents WHERE user_id = ? AND article_id = ?",
            (user_id, article_id),
        ).fetchone()
        if existing is not None:
            document_id = int(existing["id"])
            # 收藏来源升级为显式来源：取消收藏时不该删掉用户主动留的东西
            if existing["reason"] == REASON_FAVORITE and reason == REASON_EXPLICIT:
                conn.execute(
                    "UPDATE documents SET reason = ? WHERE id = ?",
                    (REASON_EXPLICIT, document_id),
                )
            return document_id
        _check_capacity_sync(conn, user_id)
        row = conn.execute(
            """
            INSERT INTO documents
                (user_id, title, source_type, origin, reason, article_id, byte_size, created_at)
            VALUES (?, ?, 'article', NULL, ?, ?, 0, ?)
            RETURNING id
            """,
            (user_id, _clean_title(title), reason, article_id, to_iso(now)),
        ).fetchone()
        if row is None:
            raise RuntimeError("插入文档后没有拿到 id")
        return int(row["id"])

    document_id = await db.run_write(_sync)
    created = await get_document(db, user_id=user_id, document_id=document_id)
    if created is None:
        raise RuntimeError("文档创建后读取失败")
    return created


async def drop_favorite_documents(
    db: Database, *, user_id: int, article_ids: list[int]
) -> int:
    """取消收藏时清掉随之入库的记录。

    只删 `reason='favorite'` 的行；显式加入的保留。返回删除条数。
    """
    if not article_ids:
        return 0
    placeholders = ",".join("?" * len(article_ids))
    return int(
        await db.run_write(
            _drop_favorite_sync, user_id, tuple(article_ids), placeholders
        )
    )


def _drop_favorite_sync(
    conn: sqlite3.Connection, user_id: int, article_ids: tuple[int, ...], placeholders: str
) -> int:
    cursor = conn.execute(
        f"DELETE FROM documents WHERE user_id = ? AND reason = 'favorite'"
        f" AND article_id IN ({placeholders})",
        (user_id, *article_ids),
    )
    return max(0, cursor.rowcount)


async def delete_document(db: Database, *, user_id: int, document_id: int) -> bool:
    """删除文档，片段由外键级联清掉。"""
    cursor = await db.run_write(
        lambda conn, uid, did: conn.execute(
            "DELETE FROM documents WHERE id = ? AND user_id = ?", (did, uid)
        ),
        user_id,
        document_id,
    )
    return max(0, cursor.rowcount) > 0


async def save_chunks(
    db: Database, *, document_id: int, chunks: list[tuple[int, str, int]]
) -> None:
    """写入片段。chunks 是 (seq, text, token_count)，整批一个事务。"""
    if not chunks:
        return
    await db.execute_many(
        "INSERT INTO document_chunks (document_id, seq, text, token_count)"
        " VALUES (?, ?, ?, ?)",
        [(document_id, seq, text, tokens) for seq, text, tokens in chunks],
    )


async def list_chunks(db: Database, *, document_id: int) -> list[ChunkRow]:
    rows = await db.fetch_all(
        "SELECT id, document_id, seq, text, token_count, embedding, embedding_model"
        " FROM document_chunks WHERE document_id = ? ORDER BY seq",
        (document_id,),
    )
    return [
        ChunkRow(
            id=int(row["id"]),
            document_id=int(row["document_id"]),
            seq=int(row["seq"]),
            text=str(row["text"]),
            token_count=int(row["token_count"]),
            embedding=bytes(row["embedding"]) if row["embedding"] else None,
            embedding_model=str(row["embedding_model"]) if row["embedding_model"] else None,
        )
        for row in rows
    ]


async def count_chunks(db: Database, *, user_id: int) -> int:
    row = await db.fetch_one(
        """
        SELECT COUNT(*) AS n
        FROM document_chunks c JOIN documents d ON d.id = c.document_id
        WHERE d.user_id = ?
        """,
        (user_id,),
    )
    return int(row["n"]) if row else 0


def _orphan_article_documents_sync(conn: sqlite3.Connection) -> list[int]:
    """修数据用：文章被删但文档记录还在的情况。

    正常路径由 ON DELETE CASCADE 处理；这个函数留给"导入旧库"或
    手工改动后的自愈，不在请求路径上调用。
    """
    rows = conn.execute(
        "SELECT d.id FROM documents d"
        " LEFT JOIN articles a ON a.id = d.article_id"
        " WHERE d.article_id IS NOT NULL AND a.id IS NULL"
    ).fetchall()
    return [int(row["id"]) for row in rows]


__all__ = [
    "Document",
    "ChunkRow",
    "KbError",
    "MAX_DOCUMENTS_PER_USER",
    "REASON_EXPLICIT",
    "REASON_FAVORITE",
    "SOURCE_ARTICLE",
    "SOURCE_NOTE",
    "SOURCE_UPLOAD",
    "add_article",
    "count_chunks",
    "count_documents",
    "create_document",
    "delete_document",
    "drop_favorite_documents",
    "get_document",
    "list_chunks",
    "list_documents",
    "save_chunks",
]
