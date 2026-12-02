"""文章列表查询。

三个容易做错的地方：

1. **键集分页**：用 `(published_at, id)` 做游标，不用 OFFSET。
   翻页期间有新文章入库时，OFFSET 会让第二页重复第一页的最后几条，或者漏掉几条。
   键集分页的游标是"上一页最后一条的位置"，新插入的文章只会出现在列表顶部。

2. **懒创建状态**：`LEFT JOIN user_article_state` 后 NULL 视为未读。
   注意 ON 子句里必须带 `user_id = ?`，写在 WHERE 里会把未读文章全过滤掉
   （行不存在 → JOIN 出 NULL → WHERE s.user_id = ? 判 false → 未读文章消失）。

3. **范围过滤**：分类查询先查源 id 再用 `feed_id IN (...)`，不要让 SQLite
   先 JOIN 全部文章再过滤——文章表是最宽的表。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.reader import subscriptions
from airss.reader.visibility import visibility_clause
from airss.store.clock import from_iso, to_iso
from airss.store.db import Database

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


class Scope:
    ALL = "all"
    FEED = "feed"
    CATEGORY = "category"


class Filter:
    ALL = "all"
    UNREAD = "unread"
    FAVORITE = "favorite"
    READ_LATER = "read_later"


@dataclass(frozen=True)
class ArticleRow:
    id: int
    feed_id: int
    feed_title: str
    title: str
    url: str | None
    author: str | None
    published_at: datetime
    published_exact: bool
    image_url: str | None
    audio_url: str | None
    summary: str | None
    is_read: bool
    is_favorite: bool
    is_read_later: bool
    is_hidden: bool
    # 为空表示还没翻过；前端据此决定显示哪一个
    title_translated: str | None = None


@dataclass(frozen=True)
class Cursor:
    """键集游标：上一页最后一条的 (published_at, id)。"""

    published_at: str
    article_id: int

    @classmethod
    def from_row(cls, row: ArticleRow) -> Cursor:
        return cls(published_at=to_iso(row.published_at), article_id=row.id)

    def encode(self) -> str:
        return f"{self.published_at}|{self.article_id}"

    @classmethod
    def decode(cls, raw: str | None) -> Cursor | None:
        if not raw:
            return None
        try:
            moment, _, article_id = raw.rpartition("|")
            if not moment:
                return None
            return cls(published_at=moment, article_id=int(article_id))
        except ValueError:
            # 游标是前端传回来的，坏了就当从头开始，不要 500
            return None


@dataclass(frozen=True)
class Page:
    articles: list[ArticleRow]
    next_cursor: str | None
    has_more: bool


def clamp_page_size(size: int | None) -> int:
    if not size or size <= 0:
        return DEFAULT_PAGE_SIZE
    return min(size, MAX_PAGE_SIZE)


def _row_to_article(row: sqlite3.Row) -> ArticleRow:
    return ArticleRow(
        id=int(row["id"]),
        feed_id=int(row["feed_id"]),
        feed_title=str(row["feed_title"] or ""),
        title=str(row["title"] or ""),
        url=row["url"],
        author=row["author"],
        published_at=from_iso(str(row["published_at"])),
        published_exact=bool(row["published_exact"]),
        image_url=row["image_url"],
        audio_url=row["audio_url"],
        summary=row["summary"],
        is_read=bool(row["is_read"]),
        is_favorite=bool(row["is_favorite"]),
        is_read_later=bool(row["is_read_later"]),
        is_hidden=bool(row["is_hidden"]),
        title_translated=row["title_translated"],
    )


_SELECT_HEAD = """
SELECT a.id AS id, a.feed_id AS feed_id,
       COALESCE(s.custom_title, f.title) AS feed_title,
       a.title AS title, a.title_translated AS title_translated,
       a.url AS url, a.author AS author,
       a.published_at AS published_at, a.published_exact AS published_exact,
       a.image_url AS image_url, a.audio_url AS audio_url, a.summary AS summary,
       COALESCE(st.is_read, 0) AS is_read,
       COALESCE(st.is_favorite, 0) AS is_favorite,
       COALESCE(st.is_read_later, 0) AS is_read_later,
       COALESCE(st.is_hidden, 0) AS is_hidden
FROM articles a
JOIN feeds f ON f.id = a.feed_id
JOIN subscriptions s ON s.user_id = ? AND s.feed_id = a.feed_id
"""

_STATE_LEFT = "LEFT JOIN user_article_state st ON st.article_id = a.id AND st.user_id = ?\n"
_STATE_INNER = "JOIN user_article_state st ON st.article_id = a.id AND st.user_id = ?\n"

_SELECT = _SELECT_HEAD + _STATE_LEFT
# 收藏 / 稍后读走这条：状态行必须存在才可能命中筛选，INNER JOIN 让 SQLite 先把
# 稀疏的部分索引（WHERE is_favorite = 1）当成驱动表，直接取到几十行再回表，
# 而不是扫完整个源再逐篇 LEFT JOIN 判 COALESCE。实测 10 万篇规模下 37ms → 0.07ms。
_SELECT_STATE = _SELECT_HEAD + _STATE_INNER

# 未读保持 LEFT JOIN：未读是稠密条件（状态行里绝大多数都是未读），
# 反过来以状态表驱动并没有收益，实测反而慢 15%。
_INNER_STATE_FILTERS = frozenset({Filter.FAVORITE, Filter.READ_LATER})


def _escape_like(value: str) -> str:
    """转义 LIKE 的通配符。

    不转义的话，搜「100%」会把 `%` 当通配符，把整个列表都搜出来；
    搜「a_b」也会把 `_` 当单字符通配。反斜杠必须最先转义，
    否则后面补进去的转义符会被自己再转一遍。
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_where(
    *,
    user_id: int,
    scope: str,
    feed_id: int | None,
    category: str | None,
    category_feed_ids: list[int] | None,
    filter_: str,
    cursor: Cursor | None,
    tag: str | None = None,
    query: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> tuple[str, list[object]]:
    clauses: list[str] = [visibility_clause("f")]
    params: list[object] = [user_id]

    # 走 INNER JOIN 时状态行一定存在，可以去掉 COALESCE。这不只是少一层函数：
    # 部分索引的谓词是 `is_favorite = 1`，而 `COALESCE(st.is_favorite, 0) = 1`
    # SQLite 证不出等价，索引就用不上，又会退回"扫完源再逐篇回表"。
    inner_state = filter_ in _INNER_STATE_FILTERS

    # 隐藏的文章永不出现在列表里，无论过滤条件是什么
    clauses.append("st.is_hidden = 0" if inner_state else "COALESCE(st.is_hidden, 0) = 0")

    if scope == Scope.FEED:
        clauses.append("a.feed_id = ?")
        params.append(feed_id)
    elif scope == Scope.CATEGORY:
        ids = category_feed_ids or []
        if not ids:
            # 空分类不该返回"全部分类"的文章
            clauses.append("1 = 0")
        else:
            clauses.append(f"a.feed_id IN ({','.join('?' * len(ids))})")
            params.extend(ids)

    if filter_ == Filter.UNREAD:
        # 未读是稠密条件（状态表里绝大多数行都是未读），继续走 LEFT JOIN：
        # 以状态表驱动反而要多扫一遍索引，实测慢 15%。
        clauses.append("COALESCE(st.is_read, 0) = 0")
    elif filter_ == Filter.FAVORITE:
        clauses.append("st.is_favorite = 1" if inner_state else "COALESCE(st.is_favorite, 0) = 1")
    elif filter_ == Filter.READ_LATER:
        clauses.append("st.is_read_later = 1" if inner_state else "COALESCE(st.is_read_later, 0) = 1")

    if tag:
        # EXISTS 而不是 JOIN：一篇文章可能同时有多个标签，JOIN 会产出重复行，
        # 分页条数也随之不准。子查询命中即停，成本与标签数无关。
        clauses.append(
            "EXISTS (SELECT 1 FROM article_tags t WHERE t.article_id = a.id AND t.tag = ?)"
        )
        params.append(tag)

    if query:
        # 只搜文章表上的列，不 JOIN article_contents。
        # 正文表是最宽的表（一篇正文几万字节），一次 LIKE 全表扫能拖到秒级；
        # 而列表里的搜索是用来回忆"那篇讲 XX 的文章在哪"，标题与摘要够定位。
        # 需要按正文检索时走语义搜索（/api/search）。
        needle = f"%{_escape_like(query)}%"
        clauses.append(
            "(a.title LIKE ? ESCAPE '\\'"
            " OR COALESCE(a.title_translated, '') LIKE ? ESCAPE '\\'"
            " OR COALESCE(a.summary, '') LIKE ? ESCAPE '\\'"
            " OR COALESCE(a.author, '') LIKE ? ESCAPE '\\')"
        )
        params.extend([needle, needle, needle, needle])

    if since:
        clauses.append("a.published_at >= ?")
        params.append(since)

    if until:
        clauses.append("a.published_at < ?")
        params.append(until)

    if cursor is not None:
        # 严格小于，与"按 (published_at, id) 倒序"配套。
        # 用行值比较会被 SQLite 优化成单次索引扫描，不要拆成
        # (published_at < ?) OR (published_at = ? AND id < ?) —— 后者常退化成全表扫。
        clauses.append("(a.published_at, a.id) < (?, ?)")
        params.extend([cursor.published_at, cursor.article_id])

    return " AND ".join(clauses), params


async def list_articles(
    db: Database,
    *,
    user_id: int,
    scope: str = Scope.ALL,
    feed_id: int | None = None,
    category: str | None = None,
    filter_: str = Filter.ALL,
    cursor: str | None = None,
    page_size: int | None = None,
    tag: str | None = None,
    query: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> Page:
    """按范围与过滤条件取一页文章，按发布时间倒序。"""
    size = clamp_page_size(page_size)
    decoded = Cursor.decode(cursor)

    category_feed_ids: list[int] | None = None
    if scope == Scope.CATEGORY:
        category_feed_ids = await subscriptions.feeds_in_category(
            db, user_id, category or ""
        )

    where, params = _build_where(
        user_id=user_id,
        scope=scope,
        feed_id=feed_id,
        category=category,
        category_feed_ids=category_feed_ids,
        filter_=filter_,
        cursor=decoded,
        tag=(tag or "").strip() or None,
        query=(query or "").strip() or None,
        since=(since or "").strip() or None,
        until=(until or "").strip() or None,
    )

    # 收藏 / 稍后读必须用 INNER JOIN 才能让部分索引当驱动表，见 _SELECT_STATE 的注释
    select = _SELECT_STATE if filter_ in _INNER_STATE_FILTERS else _SELECT
    # select 里有两个占位符（订阅用户、状态用户），必须排在 WHERE 参数之前
    sql = f"{select} WHERE {where} ORDER BY a.published_at DESC, a.id DESC LIMIT ?"
    rows = await db.fetch_all(sql, (user_id, user_id, *params, size + 1))

    articles = [_row_to_article(row) for row in rows[:size]]
    has_more = len(rows) > size
    next_cursor = Cursor.from_row(articles[-1]).encode() if has_more and articles else None

    return Page(articles=articles, next_cursor=next_cursor, has_more=has_more)


async def article_for_user(
    db: Database, *, user_id: int, article_id: int
) -> ArticleRow | None:
    """单篇详情。同样要走可见性与订阅校验——不能靠 id 猜别人的文章。"""
    # 订阅 JOIN 已经限定为本人，不需要再补 s.user_id 条件
    where = " AND ".join([visibility_clause("f"), "a.id = ?"])
    row = await db.fetch_one(
        f"{_SELECT} WHERE {where}",
        (user_id, user_id, user_id, article_id),
    )
    return _row_to_article(row) if row else None
