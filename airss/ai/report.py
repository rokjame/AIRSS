"""阅读报告：把一段时间读过的东西归成一份带引用的报告。

与批量总结的区别在于**输入来自阅读行为**，不是"列表里选中的文章"。
所以它回答的是"我这两周读了什么、它们连起来说明什么"，而不是
"这些文章讲了什么"。这个差别决定了三个设计：

1. **只读本地已有内容，绝不联网补抓。** 用户点开一篇文章时正文通常已经
   抓过了；没抓过的用 RSS 摘要顶上，并标注来源类型。报告要的是趋势，
   为了 20 篇里的一篇去等十几秒不值得，而且抓取失败会让整份报告卡住。

2. **按篇数分预算，而不是按总字数硬截。** 20 篇 × 6000 字 ≈ 12 万字符，
   远超一次请求的上限。按 `min(PER_ARTICLE_CHARS, 总额 / 篇数)` 分配，
   篇数多时每篇都短一点，篇数少时每篇都完整——比"前几篇完整、后几篇
   全丢掉"公平得多，也不会让报告只反映前三四篇。

3. **输出必须过结构校验。** 模型偶尔会漏字段、给出不存在的编号、
   或者把 reading_order 写成 10 条。校验失败就报错重试，而不是把半个
   JSON 存进任务结果里让前端崩。

文章编号用 1..N 而不是数据库 id：让模型引用 `[3]` 比引用 `[18742]` 可靠得多，
且渲染时不需要额外查表——按编号取回 Source 就能拿到标题和链接。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime

from airss.ai import cache as ai_cache
from airss.ai import service as ai_service
from airss.ai import usage as ai_usage
from airss.ai.crypto import SecretBox
from airss.ai.prompts import READING_REPORT
from airss.ai.types import FEATURE_BATCH, ProviderError
from airss.feed import content as feed_content
from airss.job import store as job_store
from airss.reader import articles as article_store
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

MAX_ARTICLES = 20
MAX_INPUT_CHARS = 32_000
PER_ARTICLE_CHARS = 6_000
# 每段摘录至少要留这么长，否则一篇长文把预算吃光、其余全成标题党。
MIN_ARTICLE_CHARS = 400

TITLE_LIMIT = 300
FEED_LIMIT = 100

MAX_TOPICS = 12
MAX_READING_ORDER = 5
MAX_CAVEATS = 8
OVERVIEW_LIMIT = 2_000
TOPIC_TITLE_LIMIT = 200
TOPIC_SUMMARY_LIMIT = 4_000
REASON_LIMIT = 1_000
CAVEAT_LIMIT = 1_000

KIND_CACHED = "cached"
KIND_RSS_EXCERPT = "rss_excerpt"
KIND_MISSING = "missing"


class ReportError(ValueError):
    """报告无法生成。message 可直接展示。"""


@dataclass(frozen=True)
class Source:
    id: int
    article_id: int
    title: str
    url: str | None
    feed: str
    kind: str
    characters: int
    excerpt: str
    truncated: bool


@dataclass(frozen=True)
class Topic:
    title: str
    summary: str
    source_ids: list[int]


@dataclass(frozen=True)
class ReadingItem:
    source_id: int
    reason: str


@dataclass(frozen=True)
class Report:
    overview: str
    topics: list[Topic]
    reading_order: list[ReadingItem]
    caveats: list[str]


def _clip(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(0, limit - 1)] + "…"


def _per_article_budget(count: int) -> int:
    """按篇数分预算。篇数多时每篇短一点，但不低于 MIN_ARTICLE_CHARS。"""
    if count <= 0:
        return 0
    share = MAX_INPUT_CHARS // count
    return max(MIN_ARTICLE_CHARS, min(PER_ARTICLE_CHARS, share))


async def load_sources(
    db: Database, *, user_id: int, article_ids: list[int]
) -> list[Source]:
    """把文章读成待投喂的素材。

    只读已入库的正文/摘要，不在这里补抓。正文与摘要都没有的文章直接跳过——
    只有标题的素材会让模型写出"这篇文章讨论了……"这种空话。
    """
    if not article_ids:
        return []

    budget = _per_article_budget(min(len(article_ids), MAX_ARTICLES))
    sources: list[Source] = []
    for article_id in article_ids[:MAX_ARTICLES]:
        article = await article_store.article_for_user(
            db, user_id=user_id, article_id=article_id
        )
        if article is None:
            continue

        stored = await feed_content.get_content(db, article_id)
        body = ""
        kind = KIND_MISSING
        if stored is not None and stored.get("text"):
            body = str(stored["text"])
            kind = KIND_CACHED
        elif stored is not None and stored.get("html"):
            body = _strip_html(str(stored["html"]))
            kind = KIND_CACHED
        elif article.summary:
            body = article.summary
            kind = KIND_RSS_EXCERPT

        body = body.strip()
        if not body:
            continue

        characters = len(body)
        truncated = False
        if len(body) > budget:
            body = _clip(body, budget)
            truncated = True

        sources.append(
            Source(
                id=len(sources) + 1,
                article_id=article_id,
                title=_clip(article.title, TITLE_LIMIT),
                url=article.url,
                feed=_clip(article.feed_title, FEED_LIMIT),
                kind=kind,
                characters=characters,
                excerpt=body,
                truncated=truncated,
            )
        )
    return sources


_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _strip_html(html: str) -> str:
    return _SPACE_RE.sub(" ", _TAG_RE.sub(" ", html)).strip()


def build_request(
    sources: list[Source], *, period_label: str
) -> tuple[dict[str, str], str]:
    """拼出提示词参数与参与缓存指纹的原文。

    缓存内容里带上编号与来源类型：同一批文章但摘要换成正文是两份不同的
    输入，不该命中同一份缓存。
    """
    blocks: list[str] = []
    for source in sources:
        flag = "（摘要）" if source.kind == KIND_RSS_EXCERPT else ""
        extra = "，已截断" if source.truncated else ""
        blocks.append(
            f"[{source.id}] {source.title}{flag}\n"
            f"来源：{source.feed}\n"
            f"{source.excerpt}"
            f"[{extra}]"
        )
    body = "\n\n".join(blocks)
    values = {
        "period": period_label,
        "count": str(len(sources)),
        "sources": body,
    }
    fingerprint = ai_service.text_of(
        {f"{s.id}": f"{s.title}|{s.kind}|{s.excerpt}" for s in sources}
    )
    return values, fingerprint + "\x1f" + period_label


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def _loads(raw: str) -> dict[str, object]:
    text = _FENCE_RE.sub("", raw).strip()
    if len(text) > 96_000:
        raise ReportError("报告内容异常过长，请重试")
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise ReportError("模型没有返回合法的 JSON，请重试") from exc
    if not isinstance(parsed, dict):
        raise ReportError("模型返回的报告格式不正确，请重试")
    return parsed


def _require_text(payload: dict[str, object], key: str, limit: int) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ReportError(f"报告缺少必填字段 {key}，请重试")
    text = value.strip()
    if len(text) > limit:
        raise ReportError(f"报告字段 {key} 超出长度限制，请重试")
    return text


def _valid_ids(values: object, *, allowed: set[int]) -> list[int]:
    if not isinstance(values, list):
        raise ReportError("报告里的文章来源编号不是数组，请重试")
    result: list[int] = []
    for raw in values:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ReportError("报告引用了非法的文章来源编号，请重试")
        if raw not in allowed:
            raise ReportError(f"报告引用了不存在的文章来源 [{raw}]，请重试")
        if raw in result:
            raise ReportError(f"报告重复引用了文章来源 [{raw}]，请重试")
        result.append(raw)
    if not result:
        raise ReportError("报告的某个主题没有引用任何来源，请重试")
    return result


def parse_report(raw: str, *, sources: list[Source]) -> Report:
    """校验模型输出。任何不自洽都抛 ReportError，不做"尽力修"。"""
    payload = _loads(raw)
    allowed = {source.id for source in sources}

    overview = _require_text(payload, "overview", OVERVIEW_LIMIT)

    raw_topics = payload.get("topics")
    if not isinstance(raw_topics, list) or not raw_topics:
        raise ReportError("报告没有给出任何主题，请重试")
    if len(raw_topics) > MAX_TOPICS:
        raise ReportError("报告给出的主题过多，请重试")
    topics: list[Topic] = []
    for item in raw_topics:
        if not isinstance(item, dict):
            raise ReportError("报告的主题条目格式不正确，请重试")
        topics.append(
            Topic(
                title=_require_text(item, "title", TOPIC_TITLE_LIMIT),
                summary=_require_text(item, "summary", TOPIC_SUMMARY_LIMIT),
                source_ids=_valid_ids(item.get("source_ids"), allowed=allowed),
            )
        )

    raw_order = payload.get("reading_order", [])
    if not isinstance(raw_order, list):
        raise ReportError("报告的阅读顺序不是数组，请重试")
    if len(raw_order) > MAX_READING_ORDER:
        raise ReportError("报告给出的阅读顺序过长，请重试")
    reading: list[ReadingItem] = []
    seen: set[int] = set()
    for item in raw_order:
        if not isinstance(item, dict):
            raise ReportError("报告的阅读顺序条目格式不正确，请重试")
        source_id = item.get("source_id")
        if isinstance(source_id, bool) or not isinstance(source_id, int):
            raise ReportError("报告的阅读顺序引用了非法编号，请重试")
        if source_id not in allowed:
            raise ReportError(f"报告的阅读顺序引用了不存在的来源 [{source_id}]，请重试")
        if source_id in seen:
            raise ReportError(f"报告的阅读顺序重复引用了来源 [{source_id}]，请重试")
        seen.add(source_id)
        reading.append(
            ReadingItem(
                source_id=source_id,
                reason=_require_text(item, "reason", REASON_LIMIT),
            )
        )

    raw_caveats = payload.get("caveats", [])
    if not isinstance(raw_caveats, list):
        raise ReportError("报告的注意事项不是数组，请重试")
    if len(raw_caveats) > MAX_CAVEATS:
        raise ReportError("报告给出的注意事项过多，请重试")
    caveats: list[str] = []
    for item in raw_caveats:
        if not isinstance(item, str) or not item.strip():
            raise ReportError("报告的注意事项条目格式不正确，请重试")
        text = item.strip()
        if len(text) > CAVEAT_LIMIT:
            raise ReportError("报告的注意事项条目过长，请重试")
        caveats.append(text)

    return Report(
        overview=overview, topics=topics, reading_order=reading, caveats=caveats
    )


def serialize(report: Report, *, sources: list[Source]) -> str:
    """把报告连同来源表一起存进任务结果。

    前端渲染时要用标题和链接，单独存一份来源表比让它再查一遍库省事，
    也保证报告与当时看到的文章一致（文章可能后来被清理掉）。
    """
    by_id = {source.id: source for source in sources}
    return json.dumps(
        {
            "overview": report.overview,
            "topics": [
                {
                    "title": topic.title,
                    "summary": topic.summary,
                    "source_ids": topic.source_ids,
                }
                for topic in report.topics
            ],
            "reading_order": [
                {"source_id": item.source_id, "reason": item.reason}
                for item in report.reading_order
            ],
            "caveats": report.caveats,
            "sources": [
                {
                    "id": source.id,
                    "article_id": source.article_id,
                    "title": source.title,
                    "url": source.url,
                    "feed": source.feed,
                    "kind": source.kind,
                    "characters": source.characters,
                    "truncated": source.truncated,
                }
                for source in sources
                if source.id in by_id
            ],
        },
        ensure_ascii=False,
    )


async def run_report(
    db: Database,
    *,
    job_id: int,
    user_id: int,
    article_ids: list[int],
    period_label: str,
    now: datetime,
    box: SecretBox,
) -> None:
    """执行一次报告生成。任何异常都落到任务状态里，不向外抛。"""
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

    sources = await load_sources(db, user_id=user_id, article_ids=article_ids)
    if len(sources) < 2:
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="可用的文章不足两篇，无法生成报告",
        )
        return

    await job_store.update(
        db,
        job_id,
        now=now,
        status=job_store.STATUS_RUNNING,
        total=len(sources),
        progress=len(sources),
    )

    values, fingerprint = build_request(sources, period_label=period_label)
    try:
        result = await service.run(
            feature=FEATURE_BATCH,
            prompt=READING_REPORT,
            values=values,
            cache_content=fingerprint,
            max_tokens=4096,
        )
    except (ai_usage.BudgetExceeded, ProviderError) as exc:
        await job_store.update(
            db, job_id, now=now, status=job_store.STATUS_FAILED, error=str(exc)
        )
        return
    except Exception:  # noqa: BLE001
        log.exception("阅读报告生成失败")
        await job_store.update(
            db,
            job_id,
            now=now,
            status=job_store.STATUS_FAILED,
            error="生成报告时出错，请稍后重试",
        )
        return

    try:
        report = parse_report(result.text, sources=sources)
    except ReportError as exc:
        await job_store.update(
            db, job_id, now=now, status=job_store.STATUS_FAILED, error=str(exc)
        )
        return

    await job_store.update(
        db,
        job_id,
        now=now,
        status=job_store.STATUS_DONE,
        result=serialize(report, sources=sources),
    )


def spawn(
    db: Database,
    *,
    job_id: int,
    user_id: int,
    article_ids: list[int],
    period_label: str,
    now: datetime,
    box: SecretBox,
    lifecycle=None,  # noqa: ANN001
) -> asyncio.Task[None]:
    task = asyncio.create_task(
        run_report(
            db,
            job_id=job_id,
            user_id=user_id,
            article_ids=article_ids,
            period_label=period_label,
            now=now,
            box=box,
        ),
        name=f"reading-report-{job_id}",
    )
    if lifecycle is not None:
        lifecycle.track(task)
    return task


async def read_article_ids(
    db: Database, *, user_id: int, start: datetime | None, end: datetime
) -> list[int]:
    """取窗口内读过的不重复文章，按最近一次阅读时间倒序。

    一篇读了三遍只算一次：报告要的是"读了哪些"，不是"点了多少下"。
    """
    if start is None:
        rows = await db.fetch_all(
            """
            SELECT article_id, MAX(occurred_at) AS last_at
            FROM reading_events
            WHERE user_id = ? AND occurred_at < ?
            GROUP BY article_id
            ORDER BY last_at DESC
            LIMIT ?
            """,
            (user_id, to_iso(end), MAX_ARTICLES * 4),
        )
    else:
        rows = await db.fetch_all(
            """
            SELECT article_id, MAX(occurred_at) AS last_at
            FROM reading_events
            WHERE user_id = ? AND occurred_at >= ? AND occurred_at < ?
            GROUP BY article_id
            ORDER BY last_at DESC
            LIMIT ?
            """,
            (user_id, to_iso(start), to_iso(end), MAX_ARTICLES * 4),
        )
    return [int(row["article_id"]) for row in rows]


__all__ = [
    "MAX_ARTICLES",
    "MAX_INPUT_CHARS",
    "PER_ARTICLE_CHARS",
    "KIND_CACHED",
    "KIND_MISSING",
    "KIND_RSS_EXCERPT",
    "ReadingItem",
    "Report",
    "ReportError",
    "Source",
    "Topic",
    "build_request",
    "load_sources",
    "parse_report",
    "read_article_ids",
    "run_report",
    "serialize",
    "spawn",
]
