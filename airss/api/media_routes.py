"""图片代理端点。

前端把正文里的 `<img src>` 换成本站地址，由这里代为抓取。之所以不直接用
源站地址：防盗链的站点会 403，而一旦正文走过一次代理，读者再打开旧文章
时图片仍在本地，不会因为原文下线而全变成破图。

鉴权用登录态 cookie：`<img>` 请求会自动带上同源 cookie，所以这里不能要求
`Authorization` 头。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from airss.auth.http import AdminUser, CurrentUser
from airss.feed import media, video
from airss.feed.ssrf import SSRFError
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/media", tags=["media"])


class MediaConfigPayload(BaseModel):
    enabled: bool | None = None
    max_size_mb: int | None = None
    max_age_days: int | None = None


class MediaConfigResponse(BaseModel):
    enabled: bool
    max_size_mb: int
    max_age_days: int


class MediaStatsResponse(BaseModel):
    enabled: bool
    max_size_mb: int
    max_age_days: int
    used_bytes: int
    file_count: int


class PruneResponse(BaseModel):
    freed_bytes: int


class VideoStreamResponse(BaseModel):
    available: bool = False
    kind: str | None = None
    src: str | None = None
    poster: str | None = None


def _db(request: Request) -> Database:
    return request.app.state.db


def _root(request: Request):
    return media.cache_root(request.app.state.config.data_dir)


@router.get("/config")
async def get_media_config(request: Request, user: CurrentUser) -> MediaConfigResponse:
    config = await media.load_config(_db(request))
    return MediaConfigResponse(
        enabled=config.enabled,
        max_size_mb=config.max_size_mb,
        max_age_days=config.max_age_days,
    )


@router.get("/stats")
async def get_media_stats(request: Request, admin: AdminUser) -> MediaStatsResponse:
    db = _db(request)
    config = await media.load_config(db)
    data = await media.stats(_root(request), config)
    return MediaStatsResponse(**data)  # type: ignore[arg-type]


@router.put("/config")
async def set_media_config(
    request: Request, payload: MediaConfigPayload, admin: AdminUser
) -> MediaConfigResponse:
    config = await media.save_config(
        _db(request),
        enabled=payload.enabled,
        max_size_mb=payload.max_size_mb,
        max_age_days=payload.max_age_days,
    )
    return MediaConfigResponse(
        enabled=config.enabled,
        max_size_mb=config.max_size_mb,
        max_age_days=config.max_age_days,
    )


@router.post("/prune")
async def prune_media(request: Request, admin: AdminUser) -> PruneResponse:
    db = _db(request)
    config = await media.load_config(db)
    freed = await media.prune(
        _root(request),
        max_age_seconds=config.max_age_seconds,
        max_bytes=config.max_bytes,
    )
    return PruneResponse(freed_bytes=freed)


@router.get("/proxy")
async def proxy_media(
    request: Request,
    user: CurrentUser,
    url: str = Query(min_length=1, max_length=2048),
    referer: str = Query(default="", max_length=2048),
    force: bool = Query(default=False),
) -> Response:
    """取一张图。拿不到就返回 404，让前端走破图占位。"""
    db = _db(request)
    config = await media.load_config(db)
    if not config.enabled:
        # 关掉时不该有请求进来；真进来了说明前端缓存了旧开关，直接拒绝
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片缓存未启用")

    try:
        cached = await media.fetch_media(
            _root(request),
            url=url,
            referer=referer or None,
            max_age_seconds=config.max_age_seconds,
            force=force,
        )
    except SSRFError:
        # 不把具体原因回给浏览器：这类地址往往是被探测出来的内网目标
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不可用") from None

    if cached is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不可用")

    return FileResponse(
        cached.path,
        media_type=cached.content_type,
        headers={
            # 本文件不可变（URL 哈希命名），但过期由服务端控制，所以给一个
            # 短缓存再加 ETag，避免前端每次滚回旧文章都重打一次服务端
            "Cache-Control": f"public, max-age={min(config.max_age_seconds, 86400)}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/video")
async def resolve_video(
    request: Request,
    user: CurrentUser,
    src: str = Query(min_length=1, max_length=2048),
) -> VideoStreamResponse:
    """把「需要跑 JS 才能播」的嵌入页换成浏览器能直接播的流。

    返回的地址带签名（有效期约一天），前端**不要**把它写进数据库或日志，
    过期后重新调本端点即可；服务端自己也只在内存里缓存半小时。
    """
    stream = await video.resolve(src)
    if stream is None:
        return VideoStreamResponse()
    return VideoStreamResponse(
        available=True, kind=stream.kind, src=stream.src, poster=stream.poster
    )
