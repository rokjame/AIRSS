"""向量生成管线。

三条纪律：

1. **失败绝不阻断入库**。文章先能读，向量是增强。抓取路径里调
   `embed_pending` 用 try/except 全包住。
2. **可断点续跑**。不维护"待处理队列"表，而是每次查"缺向量的文章"。
   队列表会在进程被杀时留下认领未完成的行，需要额外的租约与超时；
   而"缺就是没做"是幂等的，重启后自然从缺口继续。
3. **批量比单条划算**。一次请求嵌 16 篇，请求数与费用都降一个量级。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from airss.ai.config import AiConfig
from airss.ai.crypto import SecretBox
from airss.ai.types import FEATURE_EMBEDDING, ProviderError
from airss.search import vectors
from airss.store.db import Database

log = logging.getLogger(__name__)

BATCH_SIZE = 16
MAX_CHARS_PER_ARTICLE = 2000
MAX_BATCHES_PER_RUN = 20


@dataclass(frozen=True)
class EmbedResult:
    embedded: int
    failed: int
    skipped: int
    reason: str = ""


def _text_for_embedding(title: str, summary: str, body: str) -> str:
    """拼嵌入用的文本。

    标题必须放进去：很多短讯的正文就是标题的展开，只嵌正文会丢掉
    最重要的主题信号。正文截前 2000 字符——嵌入模型对长度的收益
    在几千字后就饱和了，而按字符计费仍然照收。
    """
    parts = [title.strip()]
    text = (body or summary or "").strip()
    if text:
        parts.append(text[:MAX_CHARS_PER_ARTICLE])
    return "\n\n".join(part for part in parts if part).strip()


async def _load_pending_texts(
    db: Database, article_ids: list[int]
) -> list[tuple[int, str]]:
    if not article_ids:
        return []
    placeholders = ",".join("?" for _ in article_ids)
    rows = await db.fetch_all(
        f"""
        SELECT a.id, a.title, a.summary, c.text
        FROM articles a
        LEFT JOIN article_contents c ON c.article_id = a.id
        WHERE a.id IN ({placeholders})
        ORDER BY a.id
        """,
        tuple(article_ids),
    )
    result: list[tuple[int, str]] = []
    for row in rows:
        text = _text_for_embedding(
            str(row["title"] or ""),
            str(row["summary"] or ""),
            str(row["text"] or ""),
        )
        if text:
            result.append((int(row["id"]), text))
    return result


async def embed_articles(
    db: Database,
    provider: object,
    *,
    model: str,
    article_ids: list[int],
    now: datetime,
) -> EmbedResult:
    """给指定文章算向量。调用方负责保证 provider 有 embed 能力。"""
    if not article_ids:
        return EmbedResult(embedded=0, failed=0, skipped=0)

    pending = await _load_pending_texts(db, article_ids)
    skipped = len(article_ids) - len(pending)
    if not pending:
        return EmbedResult(embedded=0, failed=0, skipped=skipped)

    embedded = 0
    failed = 0
    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start : start + BATCH_SIZE]
        try:
            vectors_out = await provider.embed([text for _, text in batch])  # type: ignore[attr-defined]
        except ProviderError as exc:
            log.warning("向量生成失败（%d 篇）：%s", len(batch), exc)
            failed += len(batch)
            continue
        except Exception:  # noqa: BLE001 - 一条坏数据不该炸掉整批
            log.exception("向量生成出现意外错误（%d 篇）", len(batch))
            failed += len(batch)
            continue

        if len(vectors_out) != len(batch):
            log.warning(
                "向量数量不匹配：请求 %d 篇，返回 %d 条", len(batch), len(vectors_out)
            )
            failed += len(batch)
            continue

        for (article_id, _), vector in zip(batch, vectors_out):
            await vectors.save_vector(
                db,
                article_id=article_id,
                embedding=vector,
                model=model,
                now=now,
            )
            embedded += 1

    return EmbedResult(embedded=embedded, failed=failed, skipped=skipped)


async def embed_pending(
    db: Database,
    *,
    config: AiConfig,
    box: SecretBox,
    now: datetime,
    provider: object | None = None,
    batch_size: int = BATCH_SIZE,
) -> EmbedResult:
    """把库里所有缺向量的文章补上。

    换模型后旧向量已被 `invalidate_other_models` 清掉，这时它会自然地
    把全库重算一遍，不需要单独的"重建"代码路径。
    """
    _ = box  # 保留签名一致性；密钥已在 config 里
    if not config.supports_embeddings:
        return EmbedResult(
            embedded=0,
            failed=0,
            skipped=0,
            reason="未配置向量模型，语义功能不可用",
        )

    model = config.models.embedding
    if provider is None:
        from airss.ai.config import build_provider

        provider = build_provider(config, feature=FEATURE_EMBEDDING)

    total = EmbedResult(embedded=0, failed=0, skipped=0)
    for _ in range(MAX_BATCHES_PER_RUN):
        missing = await vectors.articles_missing_vectors(db, model=model, limit=batch_size)
        if not missing:
            break
        result = await embed_articles(
            db, provider, model=model, article_ids=missing, now=now
        )
        total = EmbedResult(
            embedded=total.embedded + result.embedded,
            failed=total.failed + result.failed,
            skipped=total.skipped + result.skipped,
        )
        # 一批全失败说明上游有问题，继续下一批只会反复失败并烧光预算
        if result.embedded == 0:
            break

    return total


async def switch_model(db: Database, *, new_model: str) -> int:
    """换模型：清掉旧向量，返回被清掉的数量。调用方随后触发重建。"""
    removed = await vectors.invalidate_other_models(db, keep=new_model)
    log.info("向量模型切换为 %s，清掉 %d 条旧向量", new_model, removed)
    return removed


__all__ = [
    "BATCH_SIZE",
    "EmbedResult",
    "MAX_CHARS_PER_ARTICLE",
    "embed_articles",
    "embed_pending",
    "switch_model",
]
