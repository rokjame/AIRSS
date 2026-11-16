"""批量阅读总结：先逐篇取摘要，再归纳。

为什么分两阶段而不是把所有正文塞进一次请求：
- 20 篇正文轻松超过模型上下文，硬塞会在末尾悄悄截断，被截掉的那几篇
  就白读了；
- 逐篇摘要是可缓存的，与用户单独点"摘要"产生的结果完全复用。

阶段一（map）：每篇取正文 → 摘要（命中缓存则零成本）。
阶段二（reduce）：把摘要按 40 篇一组归纳，如果组数仍大于 1 再加一层归纳。
最后一层的结果就是"重点事件 + 其余速览"，由 BATCH_REDUCE 提示词约束格式。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

from airss.ai import cache as ai_cache
from airss.ai import service as ai_service
from airss.ai import usage as ai_usage
from airss.ai.crypto import SecretBox
from airss.ai.prompts import BATCH_REDUCE, summary_prompt
from airss.ai.types import FEATURE_BATCH, FEATURE_SUMMARY, ProviderError
from airss.feed import content as feed_content
from airss.job import store as job_store
from airss.store.db import Database

log = logging.getLogger(__name__)

MAX_ARTICLES = 200
REDUCE_CHUNK = 40
MAP_CONCURRENCY = 4
TITLE_IN_PROMPT = 120
SUMMARY_IN_PROMPT = 600


@dataclass(frozen=True)
class BatchTarget:
    article_id: int
    title: str
    body: str


async def load_targets(
    db: Database, *, user_id: int, article_ids: list[int]
) -> list[BatchTarget]:
    """取待总结的文章。

    只读已入库正文，不在这里补抓：批量场景下补抓 200 个外部页面会
    让任务从"几秒"变成"几分钟"，而且多数源本来就带摘要。
    正文与摘要都没有的文章直接跳过，不占用归纳预算。
    """
    if not article_ids:
        return []

    from airss.reader.articles import article_for_user

    targets: list[BatchTarget] = []
    for article_id in article_ids:
        article = await article_for_user(db, user_id=user_id, article_id=article_id)
        if article is None:
            continue
        stored = await feed_content.get_content(db, article_id)
        body = ""
        if stored is not None and stored.get("text"):
            body = str(stored["text"])
        elif article.summary:
            body = article.summary
        if not body.strip():
            continue
        targets.append(BatchTarget(article_id=article_id, title=article.title, body=body))
    return targets


async def _summary_for(
    service: ai_service.AiService, target: BatchTarget
) -> tuple[str, str]:
    """返回 (摘要, 模型)。缓存命中时不产生调用。"""
    prompt = summary_prompt(False)
    trimmed, _ = ai_service.truncate(target.body)
    try:
        result = await service.run(
            feature=FEATURE_SUMMARY,
            prompt=prompt,
            values={"title": target.title, "body": trimmed},
            cache_content=ai_service.text_of({"title": target.title, "body": trimmed}),
        )
    except (ai_usage.BudgetExceeded, ProviderError) as exc:
        # 单篇失败不该让整个批量任务失败：跳过它，其余继续
        log.info("批量总结跳过文章 %d：%s", target.article_id, exc)
        return "", ""
    return result.text, result.model


def _clip(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


async def _reduce(
    service: ai_service.AiService, summaries: list[tuple[str, str]]
) -> str:
    """把 (标题, 摘要) 列表归纳成一段文字。超过一组时递归归并。"""
    chunks = [
        summaries[index : index + REDUCE_CHUNK]
        for index in range(0, len(summaries), REDUCE_CHUNK)
    ]

    def _render(chunk: list[tuple[str, str]]) -> str:
        return "\n".join(
            f"- {_clip(title, TITLE_IN_PROMPT)}：{_clip(summary, SUMMARY_IN_PROMPT)}"
            for title, summary in chunk
        )

    texts: list[str] = []
    for chunk in chunks:
        result = await service.run(
            feature=FEATURE_BATCH,
            prompt=BATCH_REDUCE,
            values={"count": str(len(chunk)), "summaries": _render(chunk)},
            cache_content=None,
            max_tokens=2000,
        )
        texts.append(result.text)

    if len(texts) == 1:
        return texts[0]

    # 再加一层：把各组结论当成新的"文章"归并一次
    merged = [(f"第{index + 1}组", text) for index, text in enumerate(texts)]
    final = await service.run(
        feature=FEATURE_BATCH,
        prompt=BATCH_REDUCE,
        values={"count": str(len(merged)), "summaries": _render(merged)},
        cache_content=None,
        max_tokens=2000,
    )
    return final.text


async def run_batch(
    db: Database,
    *,
    job_id: int,
    user_id: int,
    article_ids: list[int],
    now: datetime,
    box: SecretBox,
) -> None:
    """执行一次批量总结。任何异常都落到任务状态里，不向外抛。"""
    service = await ai_service.service_for(db, box, now=now)
    if not service.configured:
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="本实例还没有配置 AI 服务",
        )
        return

    targets = await load_targets(db, user_id=user_id, article_ids=article_ids)
    if not targets:
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="所选文章都没有可用的内容",
        )
        return

    await job_store.update(
        db,
        job_id,
        now=now,
        status=job_store.STATUS_RUNNING,
        total=len(targets),
        progress=0,
    )

    semaphore = asyncio.Semaphore(MAP_CONCURRENCY)
    done = 0
    pairs: list[tuple[str, str]] = []

    async def one(target: BatchTarget) -> tuple[str, str] | None:
        async with semaphore:
            text, _ = await _summary_for(service, target)
            return (target.title, text) if text else None

    tasks = [asyncio.create_task(one(target)) for target in targets]
    try:
        for finished in asyncio.as_completed(tasks):
            result = await finished
            done += 1
            if result is not None:
                pairs.append(result)
            await job_store.update(db, job_id, now=now, progress=done)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_CANCELLED,
            error="任务已取消",
        )
        raise

    if not pairs:
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="所有文章都没能生成摘要，请检查 AI 配置或预算",
        )
        return

    try:
        text = await _reduce(service, pairs)
    except (ai_usage.BudgetExceeded, ProviderError) as exc:
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error=str(exc),
        )
        return
    except Exception:  # noqa: BLE001
        log.exception("批量总结归纳阶段失败")
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="归纳阶段出错，请稍后重试",
        )
        return

    await job_store.update(
        db,
        job_id,
        now=now,
        status=job_store.STATUS_DONE,
        progress=len(targets),
        result=text,
    )


def spawn(
    db: Database,
    *,
    job_id: int,
    user_id: int,
    article_ids: list[int],
    now: datetime,
    box: SecretBox,
    lifecycle=None,  # noqa: ANN001
) -> asyncio.Task[None]:
    """起一个后台任务。调用方负责把它登记到生命周期里。"""
    task = asyncio.create_task(
        run_batch(
            db,
            job_id=job_id,
            user_id=user_id,
            article_ids=article_ids,
            now=now,
            box=box,
        ),
        name=f"batch-summary-{job_id}",
    )
    if lifecycle is not None:
        lifecycle.track(task)
    return task


__all__ = [
    "MAX_ARTICLES",
    "BatchTarget",
    "load_targets",
    "run_batch",
    "spawn",
]
