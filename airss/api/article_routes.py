"""文章列表、详情与阅读状态接口。

三个约定：

1. **列表不返回正文**。正文在 `article_contents`，按需通过
   `/api/articles/{id}/content` 取。列表一页 50 篇，带上正文就是几 MB。
2. **状态变更先校验可见性**。`set_state` 只认 (user_id, article_id)，
   不校验的话，构造一个别人文章的 id 就能给它写状态。所以每个写路径
   都先走 `article_for_user`。
3. **收藏联动知识库**。`sync_favorite` 是唯一会往知识库写文章引用的
   地方，失败只记日志，不影响收藏本身。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from airss.auth.http import CurrentUser
from airss.feed import content as feed_content
from airss.kb import favorite as kb_favorite
from airss.reader import articles as article_store
from airss.reader import changes as change_store
from airss.reader import state as state_store
from airss.reader import subscriptions
from airss.search import enrich
from airss.store.clock import Clock, from_iso, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/articles", tags=["articles"])


class ArticleItem(BaseModel):
    id: int
    feed_id: int
    feed_title: str
    title: str
    title_translated: str | None = None
    url: str | None = None
    author: str | None = None
    published_at: str
    published_exact: bool = True
    image_url: str | None = None
    audio_url: str | None = None
    summary: str | None = None
    is_read: bool = False
    is_favorite: bool = False
    is_read_later: bool = False
    is_hidden: bool = False
    # 抽取出的标签。列表页据此支持"点标签筛选"，但标签不进入导航
    tags: list[str] = []

    @classmethod
    def from_row(
        cls, row: article_store.ArticleRow, *, tags: list[str] | None = None
    ) -> ArticleItem:
        return cls(
            id=row.id,
            feed_id=row.feed_id,
            feed_title=row.feed_title,
            title=row.title,
            title_translated=row.title_translated,
            url=row.url,
            author=row.author,
            published_at=to_iso(row.published_at),
            published_exact=row.published_exact,
            image_url=row.image_url,
            audio_url=row.audio_url,
            summary=row.summary,
            is_read=row.is_read,
            is_favorite=row.is_favorite,
            is_read_later=row.is_read_later,
            is_hidden=row.is_hidden,
            tags=list(tags or []),
        )


class ArticleListResponse(BaseModel):
    articles: list[ArticleItem] = []
    next_cursor: str | None = None
    has_more: bool = False
    # 实际生效的页大小：请求 5000 条时前端要能知道自己拿到的是上限
    page_size: int = article_store.DEFAULT_PAGE_SIZE


class ContentResponse(BaseModel):
    available: bool = False
    html: str | None = None
    text: str | None = None
    source: str = ""
    fetched_at: str = ""
    error: str | None = None


class ArticleDetail(ArticleItem):
    content: ContentResponse | None = None


class StateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    is_read: bool | None = None
    is_favorite: bool | None = None
    is_read_later: bool | None = None
    is_hidden: bool | None = None


class StateResponse(BaseModel):
    article_id: int
    is_read: bool
    is_favorite: bool
    is_read_later: bool
    is_hidden: bool
    unread_delta: int = 0


class MarkAllReadRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scope: str = article_store.Scope.ALL
    feed_id: int | None = None
    category: str = ""
    # 以某篇为界批量标读：bound_article_id 是锚点，bound_direction 决定
    # 往前（before，列表里更早的那些）还是往后（after）。
    # 不传锚点就是"整个范围全部已读"。
    bound_article_id: int | None = None
    bound_direction: str = "before"


class MarkAllReadResponse(BaseModel):
    marked: int = 0


class FeedUnread(BaseModel):
    feed_id: int
    unread_count: int


class CountsResponse(BaseModel):
    total: int = 0
    feeds: list[FeedUnread] = []
    categories: list[str] = []


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


def _content_response(stored: dict[str, object] | None) -> ContentResponse:
    if stored is None:
        return ContentResponse()
    html = stored.get("html")
    text = stored.get("text")
    return ContentResponse(
        available=html is not None and html != "",
        html=html if isinstance(html, str) else None,
        text=text if isinstance(text, str) else None,
        source=str(stored.get("source") or ""),
        fetched_at=str(stored.get("fetched_at") or ""),
        error=str(stored["error"]) if stored.get("error") else None,
    )


async def _require_article(
    db: Database, *, user_id: int, article_id: int
) -> article_store.ArticleRow:
    article = await article_store.article_for_user(
        db, user_id=user_id, article_id=article_id
    )
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")
    return article


@router.get("")
async def list_articles(
    request: Request,
    user: CurrentUser,
    scope: str = Query(default=article_store.Scope.ALL, max_length=20),
    feed_id: int | None = Query(default=None),
    category: str = Query(default="", max_length=200),
    filter: str = Query(default=article_store.Filter.ALL, max_length=20),
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=article_store.DEFAULT_PAGE_SIZE),
    tag: str = Query(default="", max_length=64),
    q: str = Query(default="", max_length=200),
    since: str = Query(default="", max_length=64),
    until: str = Query(default="", max_length=64),
) -> ArticleListResponse:
    """按范围与过滤条件取一页文章。

    `limit` 不设下界错误：传 0 或负数按默认值处理（`clamp_page_size`），
    超上限则截到 `MAX_PAGE_SIZE`。

    `tag` 是筛选而非导航：传了就只看带这个标签的文章，可与范围/过滤叠加。

    `q` 在标题、译文标题、摘要、作者上做字面包含匹配（不区分大小写只对
    ASCII 生效，SQLite 的 LIKE 限制）。它不查正文——按正文检索走语义搜索，
    那是另一条链路。
    """
    db, _ = _ctx(request)
    try:
        since_iso = to_iso(from_iso(since.strip())) if since.strip() else None
        until_iso = to_iso(from_iso(until.strip())) if until.strip() else None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="时间筛选格式无效"
        ) from None

    page = await article_store.list_articles(
        db,
        user_id=user.id,
        scope=scope,
        feed_id=feed_id,
        category=category,
        filter_=filter,
        cursor=cursor,
        page_size=limit,
        tag=tag,
        query=q,
        since=since_iso,
        until=until_iso,
    )
    tags_map = await enrich.tags_of_articles(
        db, article_ids=[row.id for row in page.articles]
    )
    return ArticleListResponse(
        articles=[
            ArticleItem.from_row(row, tags=tags_map.get(row.id))
            for row in page.articles
        ],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        page_size=article_store.clamp_page_size(limit),
    )


@router.get("/counts")
async def article_counts(request: Request, user: CurrentUser) -> CountsResponse:
    """侧边栏用的未读计数。读的是去规范化列，不扫文章表。"""
    db, _ = _ctx(request)
    rows = await db.fetch_all(
        "SELECT feed_id, unread_count FROM subscriptions WHERE user_id = ?",
        (user.id,),
    )
    feeds = [
        FeedUnread(feed_id=int(row["feed_id"]), unread_count=int(row["unread_count"]))
        for row in rows
    ]
    return CountsResponse(
        total=sum(item.unread_count for item in feeds),
        feeds=feeds,
        categories=await subscriptions.list_categories(db, user.id),
    )


@router.post("/mark-all-read")
async def mark_all_read(
    request: Request, payload: MarkAllReadRequest, user: CurrentUser
) -> MarkAllReadResponse:
    """把范围内所有未读标为已读。范围解析与列表查询保持一致。

    带 `bound_article_id` 时只处理锚点某一侧的文章（`bound_direction` 为
    `before` 表示这篇及更早，`after` 表示这篇及更新），用于列表里的
    「此条以下全读 / 此条以上全读」。
    """
    db, clock = _ctx(request)

    if payload.scope == article_store.Scope.FEED:
        if payload.feed_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="按源标记需要提供 feed_id"
            )
        if await subscriptions.get_subscription(db, user.id, payload.feed_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")
        feed_ids = [payload.feed_id]
    elif payload.scope == article_store.Scope.CATEGORY:
        feed_ids = await subscriptions.feeds_in_category(db, user.id, payload.category)
    else:
        subs = await subscriptions.list_subscriptions(db, user.id)
        feed_ids = [sub.feed_id for sub in subs]

    bound: tuple[str, int, str] | None = None
    if payload.bound_article_id is not None:
        if payload.bound_direction not in ("before", "after"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="bound_direction 只能是 before 或 after"
            )
        anchor = await _require_article(
            db, user_id=user.id, article_id=payload.bound_article_id
        )
        # 锚点必须落在本次的范围内，否则"此条以下全读"会去动别的源的文章，
        # 而用户看到的列表里根本没有那些条目。
        if anchor.feed_id not in feed_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="锚点文章不在当前范围内"
            )
        bound = (to_iso(anchor.published_at), anchor.id, payload.bound_direction)

    marked = await state_store.mark_all_read(
        db, user_id=user.id, feed_ids=feed_ids, now_iso=to_iso(clock.now()), bound=bound
    )
    if marked:
        await change_store.bump_user_change_seq(db, user.id)
    return MarkAllReadResponse(marked=marked)


@router.get("/{article_id}")
async def get_article(
    request: Request, article_id: int, user: CurrentUser
) -> ArticleDetail:
    """详情。只带已缓存的正文，不做网络补抓——补抓走 `/content`。"""
    db, _ = _ctx(request)
    article = await _require_article(db, user_id=user.id, article_id=article_id)
    stored = await feed_content.get_content(db, article_id)
    tags_map = await enrich.tags_of_articles(db, article_ids=[article_id])
    return ArticleDetail(
        **ArticleItem.from_row(article, tags=tags_map.get(article_id)).model_dump(),
        content=_content_response(stored) if stored else None,
    )


@router.get("/{article_id}/content")
@router.post("/{article_id}/content")
async def get_article_content(
    request: Request,
    article_id: int,
    user: CurrentUser,
    force: bool = False,
    local_only: bool = False,
) -> ContentResponse:
    """正文。没有缓存、只有摘要或指定 force=True 时抓一次并落库（失败只记录，不抛 5xx）。兼容 GET 与 POST。

    local_only=True 时只读库内已有正文，绝不发起站外请求，也不写失败记录——
    预取这类「用户还没表达想看」的调用必须用它，否则会在后台替用户抓外站。
    """
    db, clock = _ctx(request)
    await _require_article(db, user_id=user.id, article_id=article_id)
    stored = await feed_content.get_content(db, article_id)
    if not local_only and (force or feed_content.needs_full_text(stored)):
        stored = await feed_content.fetch_full_content(db, article_id, force=force, now=clock)
    return _content_response(stored)


@router.post("/{article_id}/fetch-content")
@router.get("/{article_id}/fetch-content")
async def fetch_article_full_content(
    request: Request, article_id: int, user: CurrentUser
) -> ContentResponse:
    """按需抓取原网页全文并持久化落库。同时支持 POST 与 GET。"""
    db, clock = _ctx(request)
    await _require_article(db, user_id=user.id, article_id=article_id)
    stored = await feed_content.fetch_full_content(db, article_id, force=True, now=clock)
    return _content_response(stored)


@router.patch("/{article_id}/state")
async def update_state(
    request: Request, article_id: int, payload: StateRequest, user: CurrentUser
) -> StateResponse:
    """改阅读状态。只传要改的字段，未传的保持原值。"""
    db, clock = _ctx(request)
    await _require_article(db, user_id=user.id, article_id=article_id)

    changes = {
        key: value
        for key, value in payload.model_dump().items()
        if value is not None
    }
    if not changes:
        current = await state_store.get_state(db, user.id, article_id)
        return StateResponse(
            article_id=article_id,
            is_read=current.is_read,
            is_favorite=current.is_favorite,
            is_read_later=current.is_read_later,
            is_hidden=current.is_hidden,
        )

    now = clock.now()
    delta = await state_store.set_state(
        db, user_id=user.id, article_id=article_id, now_iso=to_iso(now), **changes
    )
    await change_store.bump_user_change_seq(db, user.id)

    # 收藏是"这篇值得留"的表达，收藏即入知识库；取消收藏时收藏来源的
    # 记录随之删除（显式加入的保留）。失败不影响收藏本身。
    if "is_favorite" in changes:
        await kb_favorite.sync_favorite(
            db,
            user_id=user.id,
            article_id=article_id,
            is_favorite=bool(changes["is_favorite"]),
            now=now,
        )

    current = await state_store.get_state(db, user.id, article_id)
    return StateResponse(
        article_id=article_id,
        is_read=current.is_read,
        is_favorite=current.is_favorite,
        is_read_later=current.is_read_later,
        is_hidden=current.is_hidden,
        unread_delta=delta,
    )


__all__ = ["router"]
