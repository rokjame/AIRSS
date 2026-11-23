"""源与文章的存储访问。

入库是并发敏感路径，所有写入都通过 Database.run_write 在单个事务里完成。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.feed.blocks import plain_text
from airss.feed.identity import article_unique_id
from airss.feed.model import EXCERPT_MAX_CHARS, RawEntry
from airss.store.clock import to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

_SPACE_RE = re.compile(r"\s+")

MAX_ENTRIES_PER_FETCH = 500


@dataclass(frozen=True)
class Feed:
    id: int
    url: str
    url_normalized: str
    title: str
    link: str | None
    image_url: str | None
    description: str | None
    source_type: str
    source_config: dict[str, object]
    visibility: str
    owner_id: int | None
    # 是否出现在公共目录。只有 public 源才可能是 True；下架为 False。
    listed: bool
    last_fetched_at: str | None
    last_success_at: str | None
    last_error: str | None
    failure_count: int
    next_refresh_at: str | None
    refresh_override: int | None
    # 上次响应的条件请求校验器。服务端不回这两个头时保持 None，下次照常全量抓。
    etag: str | None
    last_modified: str | None
    created_at: str


def _row_to_feed(row: sqlite3.Row) -> Feed:
    raw_config = row["source_config"] or "{}"
    try:
        config = json.loads(raw_config)
    except json.JSONDecodeError:
        log.warning("源 %s 的 source_config 不是合法 JSON，按空配置处理", row["id"])
        config = {}
    return Feed(
        id=row["id"],
        url=row["url"],
        url_normalized=row["url_normalized"],
        title=row["title"],
        link=row["link"],
        image_url=row["image_url"],
        description=row["description"],
        source_type=row["source_type"],
        source_config=config if isinstance(config, dict) else {},
        visibility=row["visibility"],
        owner_id=row["owner_id"],
        listed=bool(row["listed"]),
        last_fetched_at=row["last_fetched_at"],
        last_success_at=row["last_success_at"],
        last_error=row["last_error"],
        failure_count=row["failure_count"],
        next_refresh_at=row["next_refresh_at"],
        refresh_override=row["refresh_override"],
        etag=row["etag"],
        last_modified=row["last_modified"],
        created_at=row["created_at"],
    )


FEED_COLUMNS = (
    "id, url, url_normalized, title, link, image_url, description, source_type, "
    "source_config, visibility, owner_id, listed, last_fetched_at, last_success_at, "
    "last_error, failure_count, next_refresh_at, refresh_override, etag, last_modified, "
    "created_at"
)

# 带表别名的版本，供需要 JOIN 的查询使用
FEED_COLUMNS_F = ", ".join(f"f.{name.strip()}" for name in FEED_COLUMNS.split(","))


async def get_feed(db: Database, feed_id: int) -> Feed | None:
    row = await db.fetch_one(f"SELECT {FEED_COLUMNS} FROM feeds WHERE id = ?", (feed_id,))
    return _row_to_feed(row) if row else None


async def find_feed_by_url(db: Database, url_normalized: str) -> Feed | None:
    row = await db.fetch_one(
        f"SELECT {FEED_COLUMNS} FROM feeds WHERE url_normalized = ?", (url_normalized,)
    )
    return _row_to_feed(row) if row else None


async def create_feed(
    db: Database,
    *,
    url: str,
    url_normalized: str,
    title: str,
    link: str | None,
    source_type: str,
    source_config: dict[str, object],
    visibility: str,
    owner_id: int | None,
    now: datetime,
    image_url: str | None = None,
    description: str | None = None,
) -> Feed:
    """插入源。url_normalized 冲突时抛 sqlite3.IntegrityError。"""
    await db.execute(
        """
        INSERT INTO feeds (
            url, url_normalized, title, link, image_url, description,
            source_type, source_config, visibility, owner_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            url,
            url_normalized,
            title,
            link,
            image_url,
            description,
            source_type,
            json.dumps(source_config, ensure_ascii=False),
            visibility,
            owner_id,
            to_iso(now),
        ),
    )
    created = await find_feed_by_url(db, url_normalized)
    if created is None:
        raise RuntimeError("源插入后无法读回，数据库状态异常")
    return created


@dataclass(frozen=True)
class SaveResult:
    inserted: int
    updated: int
    # 新入库的文章 id，供未读计数与向量管线使用
    new_article_ids: list[int]


def _source_of(content_html: str) -> str:
    """源给的这段内容算正文还是摘要。

    源里 content:encoded 的内容通常就是全文；description 里的通常是摘要。
    这里按纯文本长度区分，与解析层 EXCERPT_MAX_CHARS 用同一个阈值。
    """
    plain = _SPACE_RE.sub(" ", plain_text(content_html)).strip()
    return "feed" if len(plain) >= EXCERPT_MAX_CHARS else "excerpt"


def _save_entries_sync(
    conn: sqlite3.Connection,
    feed: Feed,
    entries: list[RawEntry],
    now_iso: str,
) -> SaveResult:
    """在一个事务里完成 upsert。调用方保证已 BEGIN IMMEDIATE。

    关键点：用 ON CONFLICT(unique_id) DO UPDATE 而不是 INSERT OR REPLACE。
    REPLACE 会先 DELETE 再 INSERT，触发 ON DELETE CASCADE 把 article_contents
    与所有用户的阅读状态一起删掉——用户会突然发现读过的文章又变未读。
    """
    if not entries:
        return SaveResult(inserted=0, updated=0, new_article_ids=[])

    # 一次抓取最多 MAX_ENTRIES_PER_FETCH(500) 条，远低于 SQLite 的变量上限
    # （默认 32766），IN 列表可以直接展开。
    unique_ids = [
        article_unique_id(
            feed_id=feed.id,
            guid=entry.guid,
            url=entry.url,
            title=entry.title,
            published_at=to_iso(entry.published_at) if entry.published_at else None,
        )
        for entry in entries
    ]
    marks = ",".join("?" * len(unique_ids))

    # 先一次性查出哪些已经存在。这决定了 inserted/updated 的归属，
    # 也决定了哪些 id 要交给向量管线。原来每篇一次 SELECT，500 条就是
    # 500 次语句编译；现在一条。
    existing = {
        str(row["unique_id"])
        for row in conn.execute(
            f"SELECT unique_id FROM articles WHERE unique_id IN ({marks})", unique_ids
        )
    }

    # 无发布时间的条目用抓取时刻，但标记 published_exact=0，
    # 使它不会因为"时间更新"而在列表里被顶到最前。
    rows = [
        (
            feed.id,
            unique_id,
            entry.title,
            entry.url,
            entry.author,
            to_iso(entry.published_at) if entry.published_at else now_iso,
            1 if entry.published_at else 0,
            entry.image_url,
            entry.audio_url,
            entry.video_url,
            entry.summary,
            now_iso,
        )
        for unique_id, entry in zip(unique_ids, entries)
    ]

    # executemany 不返回行，所以 id 另外一次性查回来。两轮语句都是 N→1。
    conn.executemany(
        """
        INSERT INTO articles (
            feed_id, unique_id, title, url, author, published_at,
            published_exact, image_url, audio_url, video_url, summary, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(unique_id) DO UPDATE SET
            title           = excluded.title,
            url             = COALESCE(excluded.url, articles.url),
            author          = COALESCE(excluded.author, articles.author),
            image_url       = COALESCE(excluded.image_url, articles.image_url),
            audio_url       = COALESCE(excluded.audio_url, articles.audio_url),
            video_url       = COALESCE(excluded.video_url, articles.video_url),
            summary         = COALESCE(excluded.summary, articles.summary),
            fetched_at      = excluded.fetched_at
        """,
        rows,
    )

    id_by_uid = {
        str(row["unique_id"]): int(row["id"])
        for row in conn.execute(
            f"SELECT id, unique_id FROM articles WHERE unique_id IN ({marks})", unique_ids
        )
    }

    inserted = 0
    updated = 0
    new_ids: list[int] = []
    seen: set[str] = set()
    for unique_id in unique_ids:
        article_id = id_by_uid.get(unique_id)
        if article_id is None:
            # 上面刚写过，查不回来说明语句本身有问题
            raise RuntimeError(f"文章 {unique_id} 写入后没有返回 id")
        # 同一次抓取里出现重复 unique_id 时，第一次算新增、其余算更新，
        # 与逐条实现的行为一致（第二次走到 ON CONFLICT 分支）。
        if unique_id in existing or unique_id in seen:
            updated += 1
        else:
            inserted += 1
            new_ids.append(article_id)
        seen.add(unique_id)

    # 正文只在还没有正文时写入。已有正文可能是按需补抓的全文，
    # 不能被 RSS 里的摘要覆盖。
    #
    # source 要区分"源真的给了全文"和"源只给了摘要"：后者记为 'excerpt'，
    # 这样 /content 才会去补抓原网页。以前一律写 'feed'，摘要就把补抓路径
    # 短路了，用户永远只能看到 RSS 摘要。
    #
    # text 必须和 html 一起写：AI 摘要把这一列直接喂模型，只写 html 会让
    # 这些源的文章看起来"没有正文"，摘要只能退到 RSS 摘要上。
    contents = [
        (
            id_by_uid[unique_id],
            entry.content_html,
            plain_text(entry.content_html),
            _source_of(entry.content_html),
            now_iso,
        )
        for unique_id, entry in zip(unique_ids, entries)
        if entry.content_html
    ]
    if contents:
        conn.executemany(
            """
            INSERT INTO article_contents (article_id, html, text, source, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(article_id) DO NOTHING
            """,
            contents,
        )

    return SaveResult(inserted=inserted, updated=updated, new_article_ids=new_ids)


def _apply_insert_side_effects_sync(
    conn: sqlite3.Connection, feed_id: int, inserted: int, now_iso: str
) -> None:
    """新文章入库后的连带写入，必须与文章本身在同一个事务里。

    分成两次事务会让 5 秒轮询有机会看到"文章已存在但未读数没涨"的中间态，
    用户会看到刷新后角标不动的现象。

    三件事：
    1. 给每个订阅者把这个源未读数 +inserted
    2. 全局文章修订号 +1（所有订阅公共源的人靠它发现更新）
    3. 订阅者的个人变更号 +1
    """
    if inserted <= 0:
        return

    conn.execute(
        "UPDATE subscriptions SET unread_count = unread_count + ? WHERE feed_id = ?",
        (inserted, feed_id),
    )

    from airss.reader.changes import (
        bump_article_revision_sync,
        bump_users_change_seq_sync,
        subscribers_of_feeds_sync,
    )

    bump_article_revision_sync(conn, now_iso=now_iso)
    bump_users_change_seq_sync(conn, subscribers_of_feeds_sync(conn, [feed_id]))


async def save_entries(
    db: Database,
    feed: Feed,
    entries: list[RawEntry],
    *,
    now: datetime,
) -> SaveResult:
    """批量 upsert 条目。超过单次上限的部分截断（spec 4.5 的资源限制）。"""
    if len(entries) > MAX_ENTRIES_PER_FETCH:
        log.warning(
            "源 %s 一次返回 %d 条，超过上限 %d，已截断",
            feed.id,
            len(entries),
            MAX_ENTRIES_PER_FETCH,
        )
        entries = entries[:MAX_ENTRIES_PER_FETCH]

    now_iso = to_iso(now)
    return await db.run_write(_save_entries_with_effects_sync, feed, entries, now_iso)


def _save_entries_with_effects_sync(
    conn: sqlite3.Connection, feed: Feed, entries: list[RawEntry], now_iso: str
) -> SaveResult:
    result = _save_entries_sync(conn, feed, entries, now_iso)
    _apply_insert_side_effects_sync(conn, feed.id, result.inserted, now_iso)
    # 规则必须在未读数 +inserted 之后跑：规则常做"标为已读"，delta 要从已经
    # 加上去的新未读里减回来。放在前面会先减到 0 再被 +inserted 顶回去。
    if result.new_article_ids:
        from airss.reader.rules import apply_new_articles_sync

        apply_new_articles_sync(conn, feed.id, result.new_article_ids, now_iso)
    return result


async def update_feed_metadata(
    db: Database,
    feed_id: int,
    *,
    title: str | None = None,
    link: str | None = None,
    image_url: str | None = None,
    description: str | None = None,
) -> None:
    """只在源提供了非空值时更新，避免一次抓取把已有信息清空。"""
    await db.execute(
        """
        UPDATE feeds SET
            title       = COALESCE(?, title),
            link        = COALESCE(?, link),
            image_url   = COALESCE(?, image_url),
            description = COALESCE(?, description)
        WHERE id = ?
        """,
        (title or None, link or None, image_url or None, description or None, feed_id),
    )


async def record_fetch_success(
    db: Database,
    feed_id: int,
    *,
    now: datetime,
    next_refresh_at: datetime,
    etag: str | None = None,
    last_modified: str | None = None,
) -> None:
    """记一次成功抓取。

    `etag` / `last_modified` 传本次响应的值；服务端没给时传 None 会把旧值清掉，
    这是对的——源换了校验方案或不再支持条件请求时，留着旧值只会让每次请求
    都白带一个必然不匹配的头。
    """
    await db.execute(
        """
        UPDATE feeds SET
            last_fetched_at = ?,
            last_success_at = ?,
            last_error      = NULL,
            failure_count   = 0,
            next_refresh_at = ?,
            etag            = ?,
            last_modified   = ?
        WHERE id = ?
        """,
        (
            to_iso(now),
            to_iso(now),
            to_iso(next_refresh_at),
            etag,
            last_modified,
            feed_id,
        ),
    )


async def record_fetch_failure(
    db: Database,
    feed_id: int,
    *,
    now: datetime,
    error: str,
    failure_count: int,
    next_refresh_at: datetime,
) -> None:
    await db.execute(
        """
        UPDATE feeds SET
            last_fetched_at = ?,
            last_error      = ?,
            failure_count   = ?,
            next_refresh_at = ?
        WHERE id = ?
        """,
        (to_iso(now), error[:1000], failure_count, to_iso(next_refresh_at), feed_id),
    )


async def feeds_due_for_refresh(db: Database, now: datetime, *, limit: int = 100) -> list[Feed]:
    """取出到期待刷新的源。启动时用它做首批抓取。"""
    rows = await db.fetch_all(
        f"""
        SELECT {FEED_COLUMNS} FROM feeds
        WHERE next_refresh_at IS NULL OR next_refresh_at <= ?
        ORDER BY next_refresh_at IS NOT NULL, next_refresh_at
        LIMIT ?
        """,
        (to_iso(now), limit),
    )
    return [_row_to_feed(row) for row in rows]


async def set_next_refresh(db: Database, feed_id: int, when: datetime) -> None:
    await db.execute(
        "UPDATE feeds SET next_refresh_at = ? WHERE id = ?", (to_iso(when), feed_id)
    )


async def article_count(db: Database, feed_id: int) -> int:
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM articles WHERE feed_id = ?", (feed_id,))
    return int(row["n"]) if row else 0


# ---------- 公共目录与源生命周期 ----------


async def list_catalog(
    db: Database, *, user_id: int, query: str = "", limit: int = 100
) -> list[tuple[Feed, bool]]:
    """公共目录：已上架的公共源，附带"当前用户是否已订阅"。

    目录不区分用户，所以查询里只做一次 LEFT JOIN 判断订阅关系，
    而不是为每个源发一次查询。
    """
    clauses = ["f.visibility = 'public'", "f.listed = 1"]
    params: list[object] = []
    keyword = query.strip()
    if keyword:
        clauses.append("(f.title LIKE ? OR f.url LIKE ? OR f.description LIKE ?)")
        pattern = f"%{keyword}%"
        params.extend([pattern, pattern, pattern])

    rows = await db.fetch_all(
        f"""
        SELECT {FEED_COLUMNS_F},
               CASE WHEN s.user_id IS NULL THEN 0 ELSE 1 END AS is_subscribed
        FROM feeds f
        LEFT JOIN subscriptions s ON s.feed_id = f.id AND s.user_id = ?
        WHERE {' AND '.join(clauses)}
        ORDER BY f.title, f.id
        LIMIT ?
        """,
        (user_id, *params, max(1, min(limit, 500))),
    )
    return [(_row_to_feed(row), bool(row["is_subscribed"])) for row in rows]


async def set_listed(db: Database, feed_id: int, listed: bool) -> bool:
    """上架/下架公共源。私有源不能进目录，直接返回 False。"""
    row = await db.fetch_one("SELECT visibility FROM feeds WHERE id = ?", (feed_id,))
    if row is None or row["visibility"] != "public":
        return False
    await db.execute("UPDATE feeds SET listed = ? WHERE id = ?", (1 if listed else 0, feed_id))
    return True


async def set_visibility(db: Database, feed_id: int, *, visibility: str, owner_id: int | None) -> bool:
    """把私有源转公共（或反向）。文章与原订阅全部保留。"""
    row = await db.fetch_one("SELECT 1 FROM feeds WHERE id = ?", (feed_id,))
    if row is None:
        return False
    # listed 只在公共时才有意义；转私有必须同时下架，否则 CHECK 之外的语义会漂移
    await db.execute(
        "UPDATE feeds SET visibility = ?, owner_id = ?, listed = ? WHERE id = ?",
        (visibility, owner_id, 1 if visibility == "public" else 0, feed_id),
    )
    return True


async def delete_feed(db: Database, feed_id: int) -> bool:
    """删除源。文章、正文、阅读状态随外键级联清理（私有源删除的语义）。"""
    row = await db.fetch_one("SELECT 1 FROM feeds WHERE id = ?", (feed_id,))
    if row is None:
        return False
    await db.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
    return True


async def subscriber_count(db: Database, feed_id: int) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM subscriptions WHERE feed_id = ?", (feed_id,)
    )
    return int(row["n"]) if row else 0
