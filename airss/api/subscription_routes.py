"""订阅管理、公共源目录与源级操作。

三条约定：

1. **分类与排序只动本人**。它们存在 `subscriptions`，同一个公共源被两个
   用户订阅时互不影响（spec reading/subscriptions）。
2. **添加源先预览**。未带 `feed_id` 的添加请求会真的抓一次源：既校验地址
   可用，也顺手拿到真实标题。预览失败不落库。
3. **公共池策展**。member 只能建私有源，admin 建的进公共池；把私有源转
   公共也只有 admin 能做。下架不删订阅也不删文章。
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from airss.auth.http import AdminUser, CurrentUser
from airss.auth.store import User
from airss.feed import discovery as feed_discovery
from airss.feed import preview as feed_preview
from airss.feed import store as feed_store
from airss.feed.source import SOURCE_TYPES, TYPE_RSS, TYPE_SCRIPT
from airss.feed.urls import URLError, normalize_url
from airss.reader import subscriptions as subs_store
from airss.store.clock import Clock, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["subscriptions"])


class FeedItem(BaseModel):
    id: int
    url: str
    title: str
    link: str | None = None
    image_url: str | None = None
    description: str | None = None
    source_type: str = TYPE_RSS
    visibility: str = "public"
    owner_id: int | None = None
    listed: bool = True
    last_success_at: str | None = None
    last_error: str | None = None
    failure_count: int = 0

    @classmethod
    def from_feed(cls, feed: feed_store.Feed) -> FeedItem:
        return cls(
            id=feed.id,
            url=feed.url,
            title=feed.title,
            link=feed.link,
            image_url=feed.image_url,
            description=feed.description,
            source_type=feed.source_type,
            visibility=feed.visibility,
            owner_id=feed.owner_id,
            listed=feed.listed,
            last_success_at=feed.last_success_at,
            last_error=feed.last_error,
            failure_count=feed.failure_count,
        )


class SubscriptionItem(BaseModel):
    feed_id: int
    category: str = ""
    position: int = 0
    custom_title: str | None = None
    unread_count: int = 0
    created_at: str
    # '' = 跟随全局，'rendered' / 'webpage' = 该源自己的打开方式
    view_mode: str = ""
    feed: FeedItem


class CatalogItem(BaseModel):
    subscribed: bool = False
    feed: FeedItem


class SubscriptionListResponse(BaseModel):
    subscriptions: list[SubscriptionItem] = []
    categories: list[str] = []


class CategoryGroups(BaseModel):
    """按分类归组的视图。'' 一律用 `uncategorized` 承载，避免 JSON 空键。"""

    categories: dict[str, list[SubscriptionItem]] = {}
    uncategorized: list[SubscriptionItem] = []


class AddRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str = ""
    # 已存在的源直接订阅时用它，跳过预览抓取
    feed_id: int | None = None
    category: str = ""
    source_type: str = TYPE_RSS
    source_config: dict[str, object] | None = None


class UpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str | None = None
    position: int | None = None
    custom_title: str | None = None
    # '' = 恢复跟随全局；'rendered' / 'webpage' = 该源自己的打开方式
    view_mode: str | None = Field(default=None, max_length=16)


class VisibilityRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    listed: bool | None = None
    public: bool | None = None


class OkResponse(BaseModel):
    ok: bool = True
    feed_id: int = 0


class CategoryRenameRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # 完整路径，例如「技术/AI」；只改最后一段
    path: str = Field(min_length=1, max_length=subs_store.MAX_CATEGORY_LENGTH)
    name: str = Field(min_length=1, max_length=subs_store.MAX_CATEGORY_LENGTH)


class CategoryDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1, max_length=subs_store.MAX_CATEGORY_LENGTH)


class CategoryChangeResponse(BaseModel):
    affected: int = 0


class LayoutItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    feed_id: int
    category: str = Field(default="", max_length=subs_store.MAX_CATEGORY_LENGTH)


class LayoutRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # 一次拖拽受影响的源。「拖进另一个分类」会同时改 category 与 position，
    # 所以两者必须一起提交，不能拆成两个接口。
    # 顺序即新顺序：position 由服务端按数组下标算，客户端不用传。
    items: list[LayoutItem] = Field(default_factory=list, max_length=2000)


class LayoutResponse(BaseModel):
    updated: int = 0


class DiscoverRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str = ""


class DiscoveredFeed(BaseModel):
    url: str
    title: str
    entry_count: int
    via: str


class DiscoverResponse(BaseModel):
    candidates: list[DiscoveredFeed] = []


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


async def _feed_or_404(db: Database, feed_id: int) -> feed_store.Feed:
    feed = await feed_store.get_feed(db, feed_id)
    if feed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")
    return feed


def _can_read(feed: feed_store.Feed, *, user_id: int, is_admin: bool) -> bool:
    return feed.visibility == "public" or feed.owner_id == user_id or is_admin


async def _ensure_subscribable(db: Database, feed: feed_store.Feed, *, user: User) -> None:
    """下架的公共源不再接受新订阅。

    已订阅者不受影响：他们读的是订阅列表，不经过这里。取消订阅之后就算
    "新用户"了，所以这里不区分"曾经订阅过"。
    """
    if feed.visibility != "public" or feed.listed or user.is_admin:
        return
    if await subs_store.get_subscription(db, user.id, feed.id) is not None:
        return
    # 与目录一致：看不到的源按不存在处理，不暴露"它存在但下架了"
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")


async def _build_items(
    db: Database, user_id: int, rows: list[subs_store.Subscription]
) -> list[SubscriptionItem]:
    if not rows:
        return []
    feed_ids = [row.feed_id for row in rows]
    placeholders = ",".join("?" * len(feed_ids))
    feed_rows = await db.fetch_all(
        f"SELECT {feed_store.FEED_COLUMNS} FROM feeds WHERE id IN ({placeholders})",
        tuple(feed_ids),
    )
    # 订阅指向的源一定存在（外键级联删除订阅），这里不做缺失兜底
    feeds = {int(row["id"]): feed_store._row_to_feed(row) for row in feed_rows}
    return [
        SubscriptionItem(
            feed_id=row.feed_id,
            category=row.category,
            position=row.position,
            custom_title=row.custom_title,
            unread_count=row.unread_count,
            created_at=row.created_at,
            view_mode=row.view_mode,
            feed=FeedItem.from_feed(feeds[row.feed_id]),
        )
        for row in rows
        if row.feed_id in feeds
    ]


@router.get("/subscriptions")
async def list_subscriptions(request: Request, user: CurrentUser) -> SubscriptionListResponse:
    db, _ = _ctx(request)
    rows = await subs_store.list_subscriptions(db, user.id)
    return SubscriptionListResponse(
        subscriptions=await _build_items(db, user.id, rows),
        categories=await subs_store.list_categories(db, user.id),
    )


@router.get("/subscriptions/tree")
async def subscription_tree(request: Request, user: CurrentUser) -> CategoryGroups:
    """按分类分组。侧栏一次拿全，避免前端自己归并时漏掉空分类。"""
    db, _ = _ctx(request)
    items = await _build_items(db, user.id, await subs_store.list_subscriptions(db, user.id))
    grouped: dict[str, list[SubscriptionItem]] = {}
    uncategorized: list[SubscriptionItem] = []
    for item in items:
        if not item.category:
            uncategorized.append(item)
        else:
            grouped.setdefault(item.category, []).append(item)
    return CategoryGroups(categories=grouped, uncategorized=uncategorized)


@router.post("/subscriptions/discover")
async def discover_feeds(
    request: Request, payload: DiscoverRequest, user: CurrentUser
) -> DiscoverResponse:
    """把一个普通网址当入口，帮用户找出它背后的订阅源。

    常见失败是"用户贴的是首页而不是源地址"。这个接口不落库，只返回候选，
    由前端让用户挑一个再走正常的添加流程。
    """
    candidates = await feed_discovery.discover(payload.url)
    return DiscoverResponse(
        candidates=[DiscoveredFeed(**item.to_dict()) for item in candidates]  # type: ignore[arg-type]
    )


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED)
async def add_subscription(
    request: Request, payload: AddRequest, user: CurrentUser
) -> SubscriptionItem:
    """添加并订阅一个源。

    两种形态：带 `feed_id` 表示订阅目录里已有的源；只带 `url` 则先规范化、
    查重，未见过时预览抓取一次再建源。member 建的是私有源。
    """
    db, clock = _ctx(request)

    if payload.feed_id is not None:
        feed = await _feed_or_404(db, payload.feed_id)
        if not _can_read(feed, user_id=user.id, is_admin=user.is_admin):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")
    else:
        feed = await _create_from_url(
            db, clock, payload, user, data_dir=getattr(request.app.state.config, "data_dir", None)
        )

    await _ensure_subscribable(db, feed, user=user)

    try:
        await subs_store.subscribe(
            db, user_id=user.id, feed_id=feed.id, category=payload.category, now=clock.now()
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    rows = await _build_items(
        db, user.id, [s for s in await subs_store.list_subscriptions(db, user.id) if s.feed_id == feed.id]
    )
    if not rows:
        raise RuntimeError("订阅写入后读取失败")
    return rows[0]


async def _create_from_url(
    db: Database, clock: Clock, payload: AddRequest, user: User, *, data_dir: Path | None = None
) -> feed_store.Feed:
    raw = payload.url.strip()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请填写订阅地址")

    source_type = payload.source_type or TYPE_RSS
    if source_type not in SOURCE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"未知的源类型：{source_type}"
        )
    # 脚本源会真的执行服务器上的文件，只让管理员建：脚本本身是管理员放置的，
    # 但让普通成员随意引用任意脚本没有意义，出事时也难追责。
    if source_type == TYPE_SCRIPT and not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="只有管理员可以添加脚本源"
        )

    try:
        normalized = normalize_url(raw)
    except URLError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"地址格式不正确：{exc}"
        ) from exc

    existing = await feed_store.find_feed_by_url(db, normalized)
    if existing is not None:
        if not _can_read(existing, user_id=user.id, is_admin=user.is_admin):
            # 不暴露"这个地址被别人占了"，与 public-catalog 的"按不存在处理"一致
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="该地址已被其他用户的私有源占用"
            )
        return existing

    try:
        probe = await feed_preview.preview(
            raw,
            source_type=source_type,
            source_config=payload.source_config,
            data_dir=data_dir,
        )
    except feed_preview.PreviewError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    is_admin = user.is_admin
    try:
        return await feed_store.create_feed(
            db,
            url=raw,
            url_normalized=probe.url_normalized,
            title=probe.title or normalized,
            link=probe.link,
            source_type=source_type,
            source_config=payload.source_config or {},
            visibility="public" if is_admin else "private",
            owner_id=None if is_admin else user.id,
            now=clock.now(),
            image_url=probe.image_url,
            description=probe.description,
        )
    except sqlite3.IntegrityError as exc:
        # 并发添加同一个地址时，后到的那个改成复用
        raced = await feed_store.find_feed_by_url(db, probe.url_normalized)
        if raced is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="这个地址已被添加"
            ) from exc
        return raced


@router.patch("/subscriptions/{feed_id}")
async def update_subscription(
    request: Request, feed_id: int, payload: UpdateRequest, user: CurrentUser
) -> SubscriptionItem:
    """改分类、序号、自定义标题或打开方式。四个字段都只影响本人。"""
    db, _ = _ctx(request)
    if await subs_store.get_subscription(db, user.id, feed_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")

    try:
        if payload.category is not None:
            await subs_store.set_category(
                db, user_id=user.id, feed_id=feed_id, category=payload.category
            )
        if payload.position is not None:
            await subs_store.set_position(
                db, user_id=user.id, feed_id=feed_id, position=payload.position
            )
        if payload.custom_title is not None:
            await subs_store.set_custom_title(
                db, user_id=user.id, feed_id=feed_id, custom_title=payload.custom_title
            )
        if payload.view_mode is not None:
            await subs_store.set_view_mode(
                db, user_id=user.id, feed_id=feed_id, view_mode=payload.view_mode
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    rows = await _build_items(
        db,
        user.id,
        [s for s in await subs_store.list_subscriptions(db, user.id) if s.feed_id == feed_id],
    )
    if not rows:
        raise RuntimeError("订阅更新后读取失败")
    return rows[0]


@router.delete("/subscriptions/{feed_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_subscription(request: Request, feed_id: int, user: CurrentUser) -> None:
    """取消订阅。只删关系，源与文章对其他人仍然存在。"""
    db, _ = _ctx(request)
    if not await subs_store.unsubscribe(db, user_id=user.id, feed_id=feed_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订阅不存在")


@router.post("/subscriptions/categories/rename")
async def rename_category(
    request: Request, payload: CategoryRenameRequest, user: CurrentUser
) -> CategoryChangeResponse:
    """给分类改名，子分类跟着一起改。

    「技术」改成「科技」时，「技术/AI」变成「科技/AI」：用户改的是这一层的
    名字，不会想让子分类留在旧名字下面变成孤儿。
    """
    db, _ = _ctx(request)
    try:
        affected = await subs_store.rename_category(
            db, user_id=user.id, path=payload.path, new_name=payload.name
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if affected == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分类不存在")
    return CategoryChangeResponse(affected=affected)


@router.post("/subscriptions/categories/delete")
async def delete_category(
    request: Request, payload: CategoryDeleteRequest, user: CurrentUser
) -> CategoryChangeResponse:
    """删掉一层分类。订阅不会丢失，只是回到父分类。"""
    db, _ = _ctx(request)
    try:
        affected = await subs_store.delete_category(db, user_id=user.id, path=payload.path)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if affected == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分类不存在")
    return CategoryChangeResponse(affected=affected)


@router.post("/subscriptions/layout")
async def apply_layout(
    request: Request, payload: LayoutRequest, user: CurrentUser
) -> LayoutResponse:
    """批量落盘分类与顺序，一次拖拽一个事务。

    拖拽可能同时改归类（拖进别的分类）和顺序，两者分开写会露出中间态；
    前端只在松手时调一次，拖拽过程全在本地算。

    请求里 items 的先后就是新顺序，position 按数组下标生成——客户端只
    关心「谁排在谁前面」，让它自己算 position 只会多一个出错的机会。
    """
    db, _ = _ctx(request)
    items = [
        (item.feed_id, item.category, index) for index, item in enumerate(payload.items)
    ]
    try:
        updated = await subs_store.apply_layout(db, user_id=user.id, items=items)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return LayoutResponse(updated=updated)


@router.get("/feeds/catalog")
async def feed_catalog(
    request: Request,
    user: CurrentUser,
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=100),
) -> list[CatalogItem]:
    """公共源目录。下架的源不在其中，但已订阅者仍能读（走订阅列表）。"""
    db, _ = _ctx(request)
    rows = await feed_store.list_catalog(db, user_id=user.id, query=q, limit=limit)
    return [
        CatalogItem(subscribed=subscribed, feed=FeedItem.from_feed(feed))
        for feed, subscribed in rows
    ]


@router.get("/feeds/{feed_id}")
async def get_feed(request: Request, feed_id: int, user: CurrentUser) -> FeedItem:
    db, _ = _ctx(request)
    feed = await _feed_or_404(db, feed_id)
    if not _can_read(feed, user_id=user.id, is_admin=user.is_admin):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")
    return FeedItem.from_feed(feed)


@router.patch("/feeds/{feed_id}", response_model=FeedItem)
async def update_feed(
    request: Request, feed_id: int, payload: VisibilityRequest, user: AdminUser
) -> FeedItem:
    """上架/下架与转公共。都只有管理员能做。"""
    db, _ = _ctx(request)
    feed = await _feed_or_404(db, feed_id)

    if payload.public is not None:
        if payload.public:
            if feed.visibility == "public":
                pass
            else:
                await feed_store.set_visibility(db, feed_id, visibility="public", owner_id=None)
        else:
            # 转私有必须有主；公共源没有 owner，转私有就归提交者所有
            await feed_store.set_visibility(db, feed_id, visibility="private", owner_id=feed.owner_id or user.id)

    if payload.listed is not None:
        if feed.visibility != "public":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="只有公共源才能上架或下架"
            )
        await feed_store.set_listed(db, feed_id, payload.listed)

    return FeedItem.from_feed(await _feed_or_404(db, feed_id))


@router.delete("/feeds/{feed_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_feed(request: Request, feed_id: int, user: CurrentUser) -> None:
    """删除源。

    私有源只有主人能删；公共源只有管理员能删。删除会级联清理文章、正文与
    所有用户的阅读状态，因此不做软删除——软删除只会让"文章突然读不到"
    变得更难解释。
    """
    db, _ = _ctx(request)
    feed = await _feed_or_404(db, feed_id)
    is_admin = user.is_admin
    if feed.visibility == "private" and feed.owner_id != user.id and not is_admin:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")
    if feed.visibility == "public" and not is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    await feed_store.delete_feed(db, feed_id)


class RefreshResponse(BaseModel):
    feed_id: int = 0
    ok: bool = False
    inserted: int = 0
    updated: int = 0
    error: str | None = None


@router.post("/feeds/{feed_id}/refresh")
async def refresh_feed(request: Request, feed_id: int, user: CurrentUser) -> RefreshResponse:
    """手动刷新一个源。走队列，同源并发请求会被合并。"""
    from airss.feed import refresh as feed_refresh

    db, clock = _ctx(request)
    feed = await _feed_or_404(db, feed_id)
    if not _can_read(feed, user_id=user.id, is_admin=user.is_admin):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源不存在")

    queue = getattr(request.app.state, "scheduler", None)
    queue = queue.queue if queue is not None else None
    if queue is not None and not await queue.acquire(feed_id):
        # 已在抓取中：直接告诉前端稍后再看，不排队等着
        return RefreshResponse(feed_id=feed_id, ok=True)
    try:
        data_dir = getattr(request.app.state.config, "data_dir", None)
        outcome = await feed_refresh.refresh_feed(db, feed_id, now=clock, data_dir=data_dir)
    finally:
        if queue is not None:
            await queue.release(feed_id)

    return RefreshResponse(
        feed_id=feed_id,
        ok=outcome.ok,
        inserted=outcome.inserted,
        updated=outcome.updated,
        error=outcome.error,
    )


__all__ = ["router"]
