"""文章与正文缓存清理。

与 MrRSS（单用户桌面版）的关键差异：AIRSS 是多用户服务端，`article_contents`
是全局共用的——一篇文章可能同时被几十个人订阅。所以清理不能按某个人的口味来：
**只要有任何一个用户标了收藏或稍后读，这篇文章就必须原样留着**，否则一个人
点"清理"会把别人的书签变成空壳。同理，进了知识库（documents 表）的文章
也不能删，那是用户主动存下来的副本。

分两档，激进程度不同：

1. 正文缓存（默认开启，30 天）：只删 `source='fetch'` 的行——那是从原网页
   抓下来的，随时可以重抓，删掉最安全。`source='feed'` 是订阅源自己给的全文
   （例如阮一峰的 content:encoded），网上未必还有，永久保留。
   `source='excerpt'` 只有几十字节，删了不省空间还平白让下次阅读变慢，不动。

2. 文章本身（默认关闭）：连标题、发布时间一起删。这是破坏性操作，只在一个
   源长期堆积、用户明确开了保留期时才做。

删完 VACUUM 一次，否则 SQLite 只是把页标成空闲，文件不会缩小——用户点完
"清理"看到磁盘占用没变，会以为功能坏了。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from airss.store import settings as settings_store
from airss.store import settings_schema
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

KEY_ENABLED = settings_schema.CLEANUP_ENABLED.key
KEY_CONTENT_DAYS = settings_schema.CLEANUP_CONTENT_DAYS.key
KEY_ARTICLE_DAYS = settings_schema.CLEANUP_ARTICLE_DAYS.key
# 下面两个是运行状态，不登记进 settings_schema：它们不是用户能设的配置，
# 也不该被 settings 页的整表写入覆盖。
KEY_LAST_RUN = "cleanup.last_run_at"
KEY_LAST_REPORT = "cleanup.last_report"

DEFAULT_ENABLED = settings_schema.CLEANUP_ENABLED.default
DEFAULT_CONTENT_DAYS = settings_schema.CLEANUP_CONTENT_DAYS.default
DEFAULT_ARTICLE_DAYS = settings_schema.CLEANUP_ARTICLE_DAYS.default  # 0 = 从不删文章

# 单次最多删这么多条。清理持有写锁，一次删十万行会让整个服务卡住几十秒；
# 调度器每小时跑一次，分批消化即可。
MAX_PER_RUN = 2000

# 「这篇文章有没有人珍惜」的判定。收藏与稍后读都算，知识库文档算，
# 隐藏不算——隐藏恰恰是用户不想再看到它。
PROTECTED = """
    NOT EXISTS (
        SELECT 1 FROM user_article_state st
         WHERE st.article_id = a.id
           AND (st.is_favorite = 1 OR st.is_read_later = 1)
    )
    AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.article_id = a.id)
"""

_CONTENT_TARGET = f"""
    SELECT a.id FROM articles a
     WHERE a.published_at < ?
       AND EXISTS (
           SELECT 1 FROM article_contents c
            WHERE c.article_id = a.id AND c.source = 'fetch'
       )
       AND {PROTECTED}
     LIMIT ?
"""

_ARTICLE_TARGET = f"""
    SELECT a.id FROM articles a
     WHERE a.published_at < ?
       AND {PROTECTED}
     LIMIT ?
"""

# 与 PROTECTED 恰好相反：有人收藏/稍后读/存进知识库的文章数。
_PROTECTED_COUNT = """
    SELECT a.id FROM articles a
     WHERE EXISTS (
         SELECT 1 FROM user_article_state st
          WHERE st.article_id = a.id
            AND (st.is_favorite = 1 OR st.is_read_later = 1)
     )
        OR EXISTS (SELECT 1 FROM documents d WHERE d.article_id = a.id)
"""


@dataclass(frozen=True)
class CleanupConfig:
    enabled: bool
    content_retention_days: int
    article_retention_days: int

    @property
    def active(self) -> bool:
        """两个保留期都是 0 时即使开关打开也无事可做。"""
        return self.enabled and (
            self.content_retention_days > 0 or self.article_retention_days > 0
        )


@dataclass(frozen=True)
class CleanupReport:
    run_at: str
    dry_run: bool
    contents_deleted: int
    articles_deleted: int
    protected_articles: int
    cleanable_contents: int
    bytes_before: int
    bytes_after: int
    vacuumed: bool

    @property
    def freed_bytes(self) -> int:
        return max(0, self.bytes_before - self.bytes_after)

    def to_dict(self) -> dict[str, object]:
        return {
            "run_at": self.run_at,
            "dry_run": self.dry_run,
            "contents_deleted": self.contents_deleted,
            "articles_deleted": self.articles_deleted,
            "protected_articles": self.protected_articles,
            "cleanable_contents": self.cleanable_contents,
            "bytes_before": self.bytes_before,
            "bytes_after": self.bytes_after,
            "freed_bytes": self.freed_bytes,
            "vacuumed": self.vacuumed,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


async def load_config(db: Database) -> CleanupConfig:
    values = await settings_store.get_many(
        db, [KEY_ENABLED, KEY_CONTENT_DAYS, KEY_ARTICLE_DAYS]
    )
    return CleanupConfig(
        enabled=bool(settings_schema.CLEANUP_ENABLED.coerce(values.get(KEY_ENABLED))),
        content_retention_days=int(
            settings_schema.CLEANUP_CONTENT_DAYS.coerce(values.get(KEY_CONTENT_DAYS))
        ),
        article_retention_days=int(
            settings_schema.CLEANUP_ARTICLE_DAYS.coerce(values.get(KEY_ARTICLE_DAYS))
        ),
    )


async def save_config(
    db: Database, *, enabled: bool | None = None, content_days: int | None = None,
    article_days: int | None = None,
) -> CleanupConfig:
    if enabled is not None:
        await settings_store.set_value(
            db, KEY_ENABLED, settings_schema.CLEANUP_ENABLED.encode(enabled)
        )
    if content_days is not None:
        await settings_store.set_value(
            db,
            KEY_CONTENT_DAYS,
            settings_schema.CLEANUP_CONTENT_DAYS.encode(max(0, content_days)),
        )
    if article_days is not None:
        await settings_store.set_value(
            db,
            KEY_ARTICLE_DAYS,
            settings_schema.CLEANUP_ARTICLE_DAYS.encode(max(0, article_days)),
        )
    return await load_config(db)


def db_size_bytes(db: Database) -> int:
    """主库 + WAL。只看主库会漏掉尚未 checkpoint 的那部分写入。"""
    total = 0
    for suffix in ("", "-wal"):
        path = Path(str(db.path) + suffix)
        try:
            total += os.path.getsize(path)
        except OSError:
            continue
    return total


def _count_sync(conn: sqlite3.Connection, sql: str, params: tuple[object, ...]) -> int:
    row = conn.execute(f"SELECT COUNT(*) AS n FROM ({sql})", params).fetchone()
    return int(row["n"]) if row is not None else 0


async def preview(db: Database, *, now: datetime) -> CleanupReport:
    """只统计不删除。给界面一个"这次会清掉多少"的数字，避免盲点。"""
    return await _run(db, now=now, dry_run=True)


async def run(db: Database, *, now: datetime) -> CleanupReport:
    return await _run(db, now=now, dry_run=False)


async def _run(db: Database, *, now: datetime, dry_run: bool) -> CleanupReport:
    config = await load_config(db)
    stamp = to_iso(now)
    before = db_size_bytes(db)

    if not config.active:
        return CleanupReport(
            run_at=stamp,
            dry_run=dry_run,
            contents_deleted=0,
            articles_deleted=0,
            protected_articles=0,
            cleanable_contents=0,
            bytes_before=before,
            bytes_after=before,
            vacuumed=False,
        )

    content_cutoff = (
        to_iso(now - timedelta(days=config.content_retention_days))
        if config.content_retention_days > 0
        else None
    )
    article_cutoff = (
        to_iso(now - timedelta(days=config.article_retention_days))
        if config.article_retention_days > 0
        else None
    )

    def _work(conn: sqlite3.Connection) -> tuple[int, int, int, int]:
        cleanable = 0
        if content_cutoff is not None:
            cleanable = _count_sync(conn, _CONTENT_TARGET, (content_cutoff, MAX_PER_RUN))
        protected = _count_sync(conn, _PROTECTED_COUNT, ())
        if dry_run:
            return (0, 0, protected, cleanable)

        contents = 0
        if content_cutoff is not None:
            cursor = conn.execute(
                f"DELETE FROM article_contents WHERE article_id IN ({_CONTENT_TARGET})",
                (content_cutoff, MAX_PER_RUN),
            )
            contents = max(0, cursor.rowcount)

        articles = 0
        if article_cutoff is not None:
            cursor = conn.execute(
                f"DELETE FROM articles WHERE id IN ({_ARTICLE_TARGET})",
                (article_cutoff, MAX_PER_RUN),
            )
            articles = max(0, cursor.rowcount)

        return (contents, articles, protected, cleanable)

    contents_deleted, articles_deleted, protected, cleanable = await db.run_write(_work)

    vacuumed = False
    if not dry_run and (contents_deleted or articles_deleted):
        try:
            await db.vacuum()
            vacuumed = True
        except sqlite3.Error as exc:  # VACUUM 失败不影响已删掉的数据
            log.warning("清理后 VACUUM 失败：%s", exc)

    after = db_size_bytes(db)
    report = CleanupReport(
        run_at=stamp,
        dry_run=dry_run,
        contents_deleted=contents_deleted,
        articles_deleted=articles_deleted,
        protected_articles=protected,
        cleanable_contents=cleanable,
        bytes_before=before,
        bytes_after=after,
        vacuumed=vacuumed,
    )

    if not dry_run and (contents_deleted or articles_deleted):
        log.info(
            "清理完成：正文 %d 条、文章 %d 篇，释放 %.1f MB",
            contents_deleted,
            articles_deleted,
            report.freed_bytes / 1048576,
        )
        await settings_store.set_value(db, KEY_LAST_RUN, stamp)
        await settings_store.set_value(db, KEY_LAST_REPORT, report.to_json())
        await _notify_cleanup(db, report, now=now)

    return report


async def _notify_cleanup(db: Database, report: CleanupReport, *, now: datetime) -> None:
    """告诉所有有订阅的人「刚刚删了多少」。

    清理是全库操作，删的是别人也在看的缓存，所以不区分用户；但也不能
    每跑一次就发一条（每小时一次，一天 24 条足以把通知栏清空掉一半），
    因此 coalesce=True——同一批未读清理通知只留最新一条内容。
    """
    from airss.reader import activity
    from airss.reader.changes import subscribers_of_feeds

    try:
        feed_ids = [
            int(row["id"]) for row in await db.fetch_all("SELECT id FROM feeds")
        ]
        user_ids = await subscribers_of_feeds(db, feed_ids)
        if not user_ids:
            return
        parts: list[str] = []
        if report.contents_deleted:
            parts.append(f"正文缓存 {report.contents_deleted} 条")
        if report.articles_deleted:
            parts.append(f"文章 {report.articles_deleted} 篇")
        await activity.record(
            db,
            user_ids=user_ids,
            kind=activity.KIND_CLEANUP,
            level=activity.LEVEL_INFO,
            title=f"自动清理：删除{'、'.join(parts)}",
            detail=(
                f"释放 {report.freed_bytes / 1048576:.1f} MB。"
                "收藏、稍后读与知识库里的文章不会被清理。"
            ),
            link="/settings",
            now=now,
            coalesce=True,
        )
    except Exception:  # noqa: BLE001 - 通知失败不能让清理结果变成失败
        log.exception("清理通知写入失败")



async def last_report(db: Database) -> CleanupReport | None:
    raw = await settings_store.get(db, KEY_LAST_REPORT)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    try:
        return CleanupReport(
            run_at=str(data["run_at"]),
            dry_run=bool(data.get("dry_run", False)),
            contents_deleted=int(data.get("contents_deleted", 0)),
            articles_deleted=int(data.get("articles_deleted", 0)),
            protected_articles=int(data.get("protected_articles", 0)),
            cleanable_contents=int(data.get("cleanable_contents", 0)),
            bytes_before=int(data.get("bytes_before", 0)),
            bytes_after=int(data.get("bytes_after", 0)),
            vacuumed=bool(data.get("vacuumed", False)),
        )
    except (KeyError, TypeError, ValueError):
        return None


async def stats(db: Database, *, now: datetime) -> dict[str, object]:
    """给界面用的一份快照：当前配置、库大小、可清与受保护的规模。"""
    config = await load_config(db)
    report = await preview(db, now=now)
    previous = await last_report(db)
    return {
        "config": {
            "enabled": config.enabled,
            "content_retention_days": config.content_retention_days,
            "article_retention_days": config.article_retention_days,
        },
        "db_size_bytes": report.bytes_before,
        "cleanable_contents": report.cleanable_contents,
        "protected_articles": report.protected_articles,
        "last_run_at": await settings_store.get(db, KEY_LAST_RUN),
        "last_report": previous.to_dict() if previous else None,
    }


__all__ = [
    "DEFAULT_ARTICLE_DAYS",
    "DEFAULT_CONTENT_DAYS",
    "KEY_ARTICLE_DAYS",
    "KEY_CONTENT_DAYS",
    "KEY_ENABLED",
    "CleanupConfig",
    "CleanupReport",
    "db_size_bytes",
    "last_report",
    "load_config",
    "preview",
    "run",
    "save_config",
    "stats",
]
