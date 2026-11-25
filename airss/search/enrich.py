"""入库后的标签与实体抽取。

这是唯一"每篇都调一次大模型"的管线，成本在 $0.0003/篇量级——1000 篇/天
约 $9/月。所以它必须能关：`tagging_enabled=false` 时新文章不入队，
但已有标签保留（关掉不等于清空，用户可能只是想暂停花钱）。

标签与实体的用途被刻意分开：
- 标签是**筛选项**，帮你在列表里缩小范围，不进主导航（几百个标签的
  侧边栏没人看）
- 实体是**追踪对象**，用来串时间线看"某公司最近发生了什么"
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from airss.ai.config import AiConfig
from airss.ai.prompts import TAGGING
from airss.ai.service import AiError
from airss.ai.types import FEATURE_TAGGING
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

MAX_TAGS = 5
MAX_TAG_LENGTH = 24
MAX_ENTITY_LENGTH = 64
MAX_ENTITIES = 10
VALID_KINDS = ("person", "org", "product", "place", "event", "other")

# 连续这么多次拿不到结果就认为上游有问题，本轮不再继续。
# 与 `airss/ai/titles.py` 的同名阈值保持一致，两个批量任务的行为要能对照。
ENRICH_MAX_CONSECUTIVE_FAILURES = 3

_TAG_NOISE = re.compile(r"[\s\u3000]+")


@dataclass(frozen=True)
class Extraction:
    tags: list[str]
    entities: list[tuple[str, str]]


@dataclass(frozen=True)
class EnrichResult:
    processed: int
    failed: int
    skipped: int
    reason: str = ""


def _clean_tag(raw: str) -> str:
    tag = _TAG_NOISE.sub("", str(raw or "").strip())
    # 去掉模型偶尔带上的 # 与引号
    tag = tag.strip("#\"'“”‘’《》 ")
    return tag[:MAX_TAG_LENGTH]


def _clean_kind(raw: str) -> str:
    kind = str(raw or "").strip().lower()
    return kind if kind in VALID_KINDS else "other"


def parse_extraction(raw: str) -> Extraction:
    """解析模型返回的 JSON。

    模型有相当概率在 JSON 外面套 Markdown 代码块，或在前面加一句
    "好的，以下是结果"。先截取第一个 `{` 到最后一个 `}` 再解析，
    这比要求模型完美输出更省事。
    """
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return Extraction(tags=[], entities=[])

    if not isinstance(payload, dict):
        return Extraction(tags=[], entities=[])

    tags: list[str] = []
    seen_tags: set[str] = set()
    raw_tags = payload.get("tags")
    if isinstance(raw_tags, list):
        for item in raw_tags:
            tag = _clean_tag(str(item))
            if not tag or tag in seen_tags:
                continue
            seen_tags.add(tag)
            tags.append(tag)
            if len(tags) >= MAX_TAGS:
                break

    entities: list[tuple[str, str]] = []
    seen_entities: set[tuple[str, str]] = set()
    raw_entities = payload.get("entities")
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:MAX_ENTITY_LENGTH]
            if not name:
                continue
            kind = _clean_kind(str(item.get("kind") or ""))
            key = (name.lower(), kind)
            if key in seen_entities:
                continue
            seen_entities.add(key)
            entities.append((name, kind))
            if len(entities) >= MAX_ENTITIES:
                break

    return Extraction(tags=tags, entities=entities)


def _save_tags_sync(conn: sqlite3.Connection, article_id: int, tags: list[str], now_iso: str) -> None:
    """只保留 ai 来源的标签重写；manual 标签一律不动。

    人工加的标签是用户的判断，重新抽取不该把它冲掉。
    """
    conn.execute(
        "DELETE FROM article_tags WHERE article_id = ? AND source = 'ai'", (article_id,)
    )
    if not tags:
        return
    conn.executemany(
        """
        INSERT INTO article_tags (article_id, tag, source, created_at)
        VALUES (?, ?, 'ai', ?)
        ON CONFLICT(article_id, tag) DO UPDATE SET source = 'ai'
        """,
        [(article_id, tag, now_iso) for tag in tags],
    )


def _save_entities_sync(
    conn: sqlite3.Connection,
    article_id: int,
    entities: list[tuple[str, str]],
    now_iso: str,
) -> None:
    conn.execute("DELETE FROM article_entities WHERE article_id = ?", (article_id,))

    for name, kind in entities:
        name_lower = name.lower()
        existing = conn.execute(
            "SELECT id, merged_into FROM entities WHERE name_lower = ? AND kind = ?",
            (name_lower, kind),
        ).fetchone()
        if existing is not None:
            entity_id = int(existing["id"])
            # 已被合并到别处的实体，指向合并目标
            target = existing["merged_into"]
            if target is not None:
                entity_id = int(target)
        else:
            cursor = conn.execute(
                """
                INSERT INTO entities (name, name_lower, kind, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (name, name_lower, kind, now_iso),
            )
            raw_id = cursor.lastrowid
            if raw_id is None:
                raise RuntimeError("插入实体后没有拿到 id")
            entity_id = int(raw_id)
        conn.execute(
            """
            INSERT INTO article_entities (article_id, entity_id, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(article_id, entity_id) DO NOTHING
            """,
            (article_id, entity_id, now_iso),
        )


def _save_sync(
    conn: sqlite3.Connection,
    article_id: int,
    extraction: Extraction,
    now_iso: str,
) -> None:
    _save_tags_sync(conn, article_id, extraction.tags, now_iso)
    _save_entities_sync(conn, article_id, extraction.entities, now_iso)
    # 结果为空也要落时间戳：模型认为没什么可抽是有效结论，重试只会重复烧钱
    conn.execute(
        "UPDATE articles SET enriched_at = ? WHERE id = ?", (now_iso, article_id)
    )


async def save_extraction(
    db: Database, *, article_id: int, extraction: Extraction, now: datetime
) -> None:
    await db.run_write(_save_sync, article_id, extraction, to_iso(now))


async def extract_one(
    db: Database,
    service: object,
    *,
    article_id: int,
    now: datetime,
) -> Extraction | None:
    text = await _article_text(db, article_id)
    if text is None:
        return None
    title, body = text
    prompt = TAGGING
    values = {"title": title, "body": body[:6000]}

    try:
        result = await service.run(  # type: ignore[attr-defined]
            feature=FEATURE_TAGGING,
            prompt=prompt,
            values=values,
            cache_content=f"{title}\n\n{body[:2000]}",
            max_tokens=400,
        )
    except AiError as exc:
        log.warning("文章 %d 抽取失败：%s", article_id, exc)
        return None
    except Exception:  # noqa: BLE001
        log.exception("文章 %d 抽取出现意外错误", article_id)
        return None

    extraction = parse_extraction(result.text)
    # 空结果也落库：它同时把 enriched_at 写上，避免这篇被无限重试
    await save_extraction(db, article_id=article_id, extraction=extraction, now=now)
    return extraction


async def _article_text(db: Database, article_id: int) -> tuple[str, str] | None:
    row = await db.fetch_one(
        """
        SELECT a.title, a.summary, c.text
        FROM articles a
        LEFT JOIN article_contents c ON c.article_id = a.id
        WHERE a.id = ?
        """,
        (article_id,),
    )
    if row is None:
        return None
    title = str(row["title"] or "")
    body = str(row["text"] or row["summary"] or "")
    if not body.strip():
        return None
    return title, body


async def articles_needing_extraction(db: Database, *, limit: int = 50) -> list[int]:
    """还没抽过的文章：`enriched_at` 为空。

    不能靠"没有 ai 标签也没有实体"来判断——模型认为某篇文章没什么可抽时
    结果就是空的，那个判断会让它每轮都被重试；用户手工删掉唯一标签后
    也会被当成没抽过，删掉的标签又会被加回来。
    """
    rows = await db.fetch_all(
        """
        SELECT a.id
        FROM articles a
        WHERE a.enriched_at IS NULL
        ORDER BY a.id DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [int(row["id"]) for row in rows]


async def count_pending(db: Database) -> int:
    """还有多少篇没抽过。设置页拿它说明"按当前速度还要多久"。"""
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM articles WHERE enriched_at IS NULL"
    )
    return int(row["n"]) if row else 0


async def count_enriched_since(db: Database, *, since: datetime) -> int:
    """从某个时刻到现在抽了多少篇，用来卡每日上限。"""
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM articles WHERE enriched_at >= ?", (to_iso(since),)
    )
    return int(row["n"]) if row else 0


async def enrich_pending(
    db: Database,
    *,
    config: AiConfig,
    service: object,
    now: datetime,
    limit: int = 50,
) -> EnrichResult:
    """批量抽取。关闭时直接返回，不产生任何调用。

    `limit` 由调用方按设置项传进来；这里再叠一层每日上限——一次抓取能灌进
    几百篇，只看单轮上限的话一天下来照样能把额度烧光。
    """
    if not config.tagging_enabled:
        return EnrichResult(processed=0, failed=0, skipped=0, reason="内容增强已关闭")
    if not config.configured:
        return EnrichResult(processed=0, failed=0, skipped=0, reason="未配置 AI 服务")

    if config.tagging_daily_limit > 0:
        done = await count_enriched_since(db, since=now - timedelta(days=1))
        if done >= config.tagging_daily_limit:
            return EnrichResult(
                processed=0,
                failed=0,
                skipped=0,
                reason=f"已达每日上限 {config.tagging_daily_limit} 篇",
            )
        limit = min(limit, config.tagging_daily_limit - done)
    if limit <= 0:
        return EnrichResult(processed=0, failed=0, skipped=0)

    pending = await articles_needing_extraction(db, limit=limit)
    if not pending:
        return EnrichResult(processed=0, failed=0, skipped=0)

    processed = 0
    failed = 0
    streak = 0
    for article_id in pending:
        result = await extract_one(db, service, article_id=article_id, now=now)
        if result is None:
            failed += 1
            streak += 1
            # 和标题翻译一样：连续失败基本是上游挂了或预算耗尽，
            # 把剩下的一次性跑完只是刷一屏同样的警告。
            # 用单独的 streak 而不是复用 failed——返回值要如实汇报总失败数。
            if streak >= ENRICH_MAX_CONSECUTIVE_FAILURES:
                log.info("内容增强连续失败 %d 次，本轮停止", streak)
                break
        else:
            streak = 0
            processed += 1

    return EnrichResult(processed=processed, failed=failed, skipped=0)


# ---- 标签与实体的读取、人工维护 ----


async def list_tags(db: Database, *, user_id: int, limit: int = 200) -> list[tuple[str, int]]:
    """该用户可见文章的标签及篇数。只统计他订阅的源。"""
    rows = await db.fetch_all(
        """
        SELECT t.tag AS tag, COUNT(*) AS n
        FROM article_tags t
        JOIN articles a ON a.id = t.article_id
        JOIN feeds f ON f.id = a.feed_id
        JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE (f.visibility = 'public' OR f.owner_id = ?)
        GROUP BY t.tag
        ORDER BY n DESC, t.tag
        LIMIT ?
        """,
        (user_id, user_id, limit),
    )
    return [(str(row["tag"]), int(row["n"])) for row in rows]


async def tags_of_articles(
    db: Database, *, article_ids: list[int]
) -> dict[int, list[str]]:
    """批量取一批文章的标签。列表页用它一次性补全，避免逐篇查询。"""
    if not article_ids:
        return {}
    placeholders = ",".join("?" * len(article_ids))
    rows = await db.fetch_all(
        f"SELECT article_id, tag FROM article_tags WHERE article_id IN ({placeholders}) "
        "ORDER BY article_id, tag",
        tuple(article_ids),
    )
    result: dict[int, list[str]] = {article_id: [] for article_id in article_ids}
    for row in rows:
        result[int(row["article_id"])].append(str(row["tag"]))
    return result


async def delete_tag(db: Database, *, article_id: int, tag: str) -> bool:
    """删掉某篇的某个标签。

    删掉的标签不会在下一轮抽取时回来：是否抽过由 `articles.enriched_at`
    决定，与当前还剩几个标签无关。
    """
    return await db.run_write(_delete_tag_sync, article_id, tag)


def _delete_tag_sync(conn: sqlite3.Connection, article_id: int, tag: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM article_tags WHERE article_id = ? AND tag = ?", (article_id, tag)
    )
    return cursor.rowcount > 0


async def entity_timeline(
    db: Database, *, user_id: int, entity_id: int, limit: int = 50
) -> list[dict[str, object]]:
    rows = await db.fetch_all(
        """
        SELECT a.id, a.title, a.published_at,
               COALESCE(s.custom_title, f.title) AS feed_title
        FROM article_entities e
        JOIN articles a ON a.id = e.article_id
        JOIN feeds f ON f.id = a.feed_id
        JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE e.entity_id = ?
          AND (f.visibility = 'public' OR f.owner_id = ?)
        ORDER BY a.published_at DESC
        LIMIT ?
        """,
        (user_id, entity_id, user_id, limit),
    )
    return [
        {
            "article_id": int(row["id"]),
            "title": str(row["title"] or ""),
            "feed_title": str(row["feed_title"] or ""),
            "published_at": str(row["published_at"]),
        }
        for row in rows
    ]


@dataclass(frozen=True)
class EntityRow:
    id: int
    name: str
    kind: str
    ignored: bool
    article_count: int


async def list_entities(
    db: Database, *, user_id: int, limit: int = 200, include_ignored: bool = False
) -> list[EntityRow]:
    """该用户可见范围内的实体及提及次数。

    与 `list_tags` 一样按订阅与可见性收口——实体名本身可能泄露"你订阅了
    什么"，所以不能列出别人私有源里的人物。
    """
    clause = "" if include_ignored else "AND e.ignored = 0"
    rows = await db.fetch_all(
        f"""
        SELECT e.id AS id, e.name AS name, e.kind AS kind,
               e.ignored AS ignored, e.merged_into AS merged_into,
               COUNT(*) AS n
        FROM article_entities ae
        JOIN entities e ON e.id = ae.entity_id
        JOIN articles a ON a.id = ae.article_id
        JOIN feeds f ON f.id = a.feed_id
        JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE (f.visibility = 'public' OR f.owner_id = ?)
          AND e.merged_into IS NULL
          {clause}
        GROUP BY e.id
        ORDER BY n DESC, e.name_lower
        LIMIT ?
        """,
        (user_id, user_id, limit),
    )
    return [
        EntityRow(
            id=int(row["id"]),
            name=str(row["name"]),
            kind=str(row["kind"]),
            ignored=bool(row["ignored"]),
            article_count=int(row["n"]),
        )
        for row in rows
    ]


def _set_ignored_sync(conn: sqlite3.Connection, entity_id: int, ignored: bool) -> bool:
    cursor = conn.execute(
        "UPDATE entities SET ignored = ? WHERE id = ?", (1 if ignored else 0, entity_id)
    )
    return cursor.rowcount > 0


async def set_entity_ignored(db: Database, *, entity_id: int, ignored: bool) -> bool:
    """忽略/取消忽略一个实体。

    只翻转标志位，不动 `article_entities`——历史文章里的关联要留着，
    取消忽略后时间线能原样恢复。
    """
    return await db.run_write(_set_ignored_sync, entity_id, ignored)


async def entity_exists(db: Database, entity_id: int) -> bool:
    row = await db.fetch_one("SELECT 1 FROM entities WHERE id = ?", (entity_id,))
    return row is not None


async def merge_entities(db: Database, *, source_id: int, target_id: int) -> int:
    """把 source 合并进 target。

    不删 source 行而是置 `merged_into`：历史文章里的关联还在指向它，
    删掉会级联清空那些关联，看起来像"那篇文章的实体突然没了"。
    """
    if source_id == target_id:
        return 0
    return await db.run_write(_merge_sync, source_id, target_id)


def _merge_sync(conn: sqlite3.Connection, source_id: int, target_id: int) -> int:
    rows = conn.execute(
        "SELECT article_id FROM article_entities WHERE entity_id = ?", (source_id,)
    ).fetchall()
    moved = 0
    for row in rows:
        article_id = int(row["article_id"])
        conn.execute(
            """
            INSERT INTO article_entities (article_id, entity_id, created_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(article_id, entity_id) DO NOTHING
            """,
            (article_id, target_id),
        )
        moved += 1
    conn.execute("DELETE FROM article_entities WHERE entity_id = ?", (source_id,))
    conn.execute("UPDATE entities SET merged_into = ? WHERE id = ?", (target_id, source_id))
    return moved


__all__ = [
    "EnrichResult",
    "EntityRow",
    "Extraction",
    "articles_needing_extraction",
    "count_enriched_since",
    "count_pending",
    "delete_tag",
    "enrich_pending",
    "entity_exists",
    "entity_timeline",
    "extract_one",
    "list_entities",
    "list_tags",
    "merge_entities",
    "parse_extraction",
    "save_extraction",
    "set_entity_ignored",
    "tags_of_articles",
]
