"""原网页模式的代理端点。

三件事：整页快照、样式表、子资源。它们的共同点是"由服务端去取，再换成本站
地址回给浏览器"——直接 iframe 原站会被 `X-Frame-Options` / CSP 拦掉，
直接引用原站资源又会被防盗链拦掉。

安全边界写在 `airss/feed/webpage.py` 的模块文档里，这里只补接口层约束：
一律要求登录态（否则等于给公网提供一个免费代理），失败统一 404 且不回原因
（理由同图片代理：错误信息本身就是个端口扫描器）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from airss.auth.http import CurrentUser
from airss.feed import webpage
from airss.feed.ssrf import SSRFError

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webpage", tags=["webpage"])


def _unavailable(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=what)


@router.get("/proxy")
async def proxy_page(
    user: CurrentUser,
    url: str = Query(min_length=1, max_length=2048),
) -> Response:
    """整页快照。返回的 HTML 已被消毒，可以直接进 iframe。"""
    try:
        html, _final = await webpage.fetch_page(url)
    except SSRFError:
        raise _unavailable("页面不可用") from None
    except (ValueError, OSError) as exc:
        log.debug("网页抓取失败 %s：%s", url, exc)
        raise _unavailable("页面不可用") from None

    if not html:
        raise _unavailable("页面不可用")

    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            # 上游的 X-Frame-Options 与 CSP 在这里已经无意义（内容是我们改写的），
            # 由本头的 CSP 接管：脚本一律不许执行，表单不许提交
            "Content-Security-Policy": webpage.PAGE_CSP,
            "X-Content-Type-Options": "nosniff",
            # 快照随时间变化，缓存太久会让"刷新"看到旧页面
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/css")
async def proxy_css(
    user: CurrentUser,
    url: str = Query(min_length=1, max_length=2048),
) -> Response:
    """样式表。其中的 url() 已被改成代理地址。"""
    try:
        css = await webpage.fetch_css(url)
    except SSRFError:
        raise _unavailable("样式表不可用") from None
    except ValueError as exc:
        log.debug("样式表不可用 %s：%s", url, exc)
        raise _unavailable("样式表不可用") from None

    if css is None:
        raise _unavailable("样式表不可用")

    return Response(
        content=css,
        media_type="text/css; charset=utf-8",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/resource")
async def proxy_resource(
    request: Request,
    user: CurrentUser,
    url: str = Query(min_length=1, max_length=2048),
    referer: str = Query(default="", max_length=2048),
) -> Response:
    """字体、音视频这类不进图片缓存的子资源。"""
    try:
        fetched = await webpage.fetch_resource(url, referer=referer or None)
    except SSRFError:
        raise _unavailable("资源不可用") from None
    except ValueError as exc:
        log.debug("子资源不可用 %s：%s", url, exc)
        raise _unavailable("资源不可用") from None

    if fetched is None:
        raise _unavailable("资源不可用")

    body, content_type = fetched
    return Response(
        content=body,
        media_type=content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )
