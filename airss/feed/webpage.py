"""原网页模式：把整页 HTML 抓回来，消毒后交给 `<iframe>` 显示。

为什么不是"直接 iframe 原站"：绝大多数站点带 `X-Frame-Options: DENY` 或
CSP `frame-ancestors`，浏览器会拒绝渲染。所以必须由服务端取回、改写、再给前端。

**和多用户服务的冲突点**：MrRSS 是单用户桌面应用，它把第三方 HTML 连脚本一起
代理到本机端口上执行也没事。AIRSS 的会话是 httpOnly cookie，同源下允许第三方
脚本执行等于把整个 API 交给对方——一段 `fetch('/api/articles/1/state')` 就能
替用户改状态。所以这里的策略是**彻底不执行**：

- 删除 `<script>`、`<iframe>`、`<object>`、`<embed>` 与所有 `on*` 事件属性；
- 响应头再补一道 CSP `default-src 'none'`，即使漏删一个 `<script>` 也不会运行；
- `form-action 'none'` 防止页面里的表单替用户向本站提交请求；
- `frame-ancestors 'self'` 防止别的站点把我们的代理嵌进自己的页面。

代价是 SPA 站点（正文靠 JS 渲染）会显示不全。这类站点本来也抽不出正文，
补抓全文时同样失败，两种模式的表现是一致的。

资源改写：`<img>` 走已有的 `/api/media/proxy`（带磁盘缓存、魔数校验），
其余（样式表、字体、音视频、CSS 里的 `url()`）走 `/api/webpage/resource`
与 `/api/webpage/css`。样式表必须单独过一遍，因为 CSS 里的 `url()` 是相对
样式表自身路径解析的，直接透传会全部 404。
"""

from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import quote, urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser, LexborNode

from airss.feed.content import _decode
from airss.feed.fetch import FetchError, fetch

log = logging.getLogger(__name__)

PAGE_MAX_BYTES = 4 * 1024 * 1024
CSS_MAX_BYTES = 1024 * 1024
RESOURCE_MAX_BYTES = 8 * 1024 * 1024

MEDIA_PROXY = "/api/media/proxy"
RESOURCE_PROXY = "/api/webpage/resource"
CSS_PROXY = "/api/webpage/css"

# 页面文档的 CSP。收紧到只剩"能显示"：脚本一律不执行，表单不许提交。
PAGE_CSP = (
    "default-src 'none'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; "
    "media-src 'self'; "
    "form-action 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'self'"
)

# 子资源只放行媒体类。绝不能放 text/html：那会让本端点变成任意网页的
# 同源代理，等于给自己开一个存储型 XSS。
RESOURCE_TYPES = ("image/", "font/", "video/", "audio/")
RESOURCE_TYPE_EXACT = frozenset(
    {
        "application/font-woff",
        "application/font-woff2",
        "application/x-font-woff",
        "application/vnd.ms-fontobject",
        "application/octet-stream",  # 部分图床/字体 CDN 只给这个，靠扩展名兜底
    }
)

# 这些标签整体丢掉：不是正文，而且留下来就会被浏览器当成可执行/可嵌入内容
_DROP_SELECTORS = (
    "script",
    "iframe",
    "frame",
    "frameset",
    "object",
    "embed",
    "applet",
    "base",
    "link[rel='preload']",
    "link[rel='prefetch']",
    "link[rel='preconnect']",
    "link[rel='dns-prefetch']",
    "link[rel='modulepreload']",
    "meta[http-equiv='refresh']",
    "meta[http-equiv='Content-Security-Policy']",
)

# 懒加载图片：脚本被禁后 data-src 不会被提升到 src，只能由我们代劳
_LAZY_ATTRS = ("data-src", "data-original", "data-lazy-src", "data-actualsrc", "data-url")

_CSS_URL = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I)
# 只处理相对地址与绝对 http(s)，data:/blob:/# 原样留着
_SKIP_SCHEMES = ("data:", "blob:", "javascript:", "mailto:", "tel:", "about:", "#")

_client: httpx.AsyncClient | None = None
_client_lock = asyncio.Lock()


async def _client_for_pages() -> httpx.AsyncClient:
    global _client
    async with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=False,  # 逐跳由 fetch 校验
            )
        return _client


async def close_client() -> None:
    global _client
    async with _client_lock:
        if _client is not None and not _client.is_closed:
            await _client.aclose()
        _client = None


def _absolute(value: str, base_url: str) -> str | None:
    """相对地址转绝对。返回 None 表示这个地址不需要/不能代理。"""
    value = (value or "").strip()
    if not value or value.startswith(_SKIP_SCHEMES):
        return None
    absolute = urljoin(base_url, value)
    parts = urlsplit(absolute)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return absolute


def _proxy_url(endpoint: str, url: str, referer: str) -> str:
    return f"{endpoint}?url={quote(url, safe='')}&referer={quote(referer, safe='')}"


def _rewrite_css_urls(css: str, css_url: str) -> str:
    """把样式表里的 url() 改成代理地址。

    相对路径要按**样式表自身**的地址解析，而不是页面地址——很多站点的
    样式表放在 /static/css/ 下，图片写成 ../img/x.png。
    """

    def replace(match: re.Match[str]) -> str:
        raw = match.group(2).strip()
        absolute = _absolute(raw, css_url)
        if absolute is None:
            return match.group(0)
        return f"url('{_proxy_url(RESOURCE_PROXY, absolute, css_url)}')"

    return _CSS_URL.sub(replace, css)


def _rewrite_attr(node: LexborNode, attr: str, endpoint: str, page_url: str) -> None:
    value = node.attrs.get(attr)
    if not value:
        return
    absolute = _absolute(value, page_url)
    if absolute is None:
        return
    node.attrs[attr] = _proxy_url(endpoint, absolute, page_url)


def _rewrite_srcset(node: LexborNode, page_url: str) -> None:
    raw = node.attrs.get("srcset")
    if not raw:
        return
    parts: list[str] = []
    for candidate in raw.split(","):
        bits = candidate.strip().split()
        if not bits:
            continue
        absolute = _absolute(bits[0], page_url)
        if absolute is None:
            parts.append(candidate.strip())
            continue
        tail = " " + " ".join(bits[1:]) if len(bits) > 1 else ""
        parts.append(_proxy_url(MEDIA_PROXY, absolute, page_url) + tail)
    if parts:
        node.attrs["srcset"] = ", ".join(parts)


def _promote_lazy_image(node: LexborNode) -> None:
    src = (node.attrs.get("src") or "").strip()
    if src and not src.startswith(("data:", "about:", "blob:")):
        return
    for attr in _LAZY_ATTRS:
        candidate = (node.attrs.get(attr) or "").strip()
        if candidate and not candidate.startswith(("data:", "about:")):
            node.attrs["src"] = candidate
            return


def _strip_event_attrs(tree: LexborHTMLParser) -> None:
    for node in tree.css("*"):
        attrs = node.attributes
        stale = [key for key in attrs if key.lower().startswith("on") or key.lower() == "ping"]
        for key in stale:
            del node.attrs[key]


def rewrite_page(html: str, page_url: str) -> str:
    """把整页 HTML 改写成本站可安全渲染的快照。

    返回的字符串里所有可能触发网络请求或执行代码的东西都已改写或删除，
    可以直接以 `text/html` 返回给浏览器，并配合 `PAGE_CSP`。
    """
    tree = LexborHTMLParser(html)

    for selector in _DROP_SELECTORS:
        for node in tree.css(selector):
            node.decompose()

    _strip_event_attrs(tree)

    for node in tree.css("img"):
        _promote_lazy_image(node)
        _rewrite_attr(node, "src", MEDIA_PROXY, page_url)
        _rewrite_srcset(node, page_url)

    for node in tree.css("source"):
        _rewrite_attr(node, "src", RESOURCE_PROXY, page_url)
        _rewrite_srcset(node, page_url)

    for node in tree.css("video"):
        _rewrite_attr(node, "src", RESOURCE_PROXY, page_url)
        _rewrite_attr(node, "poster", MEDIA_PROXY, page_url)

    for node in tree.css("audio, track"):
        _rewrite_attr(node, "src", RESOURCE_PROXY, page_url)

    for node in tree.css("link"):
        rel = (node.attrs.get("rel") or "").lower()
        if "stylesheet" in rel:
            _rewrite_attr(node, "href", CSS_PROXY, page_url)
        else:
            # 图标、manifest 之类在本站没有意义，直接删掉避免多余请求
            node.decompose()

    for node in tree.css("meta"):
        # 除字符集之外的 meta 一律不留：og:/twitter: 卡片、referrer 策略、
        # viewport 都会干扰本站的渲染环境，而字符集已经由响应头指定
        if "charset" not in node.attributes:
            node.decompose()

    for node in tree.css("a"):
        href = node.attrs.get("href")
        if not href:
            continue
        absolute = _absolute(href, page_url)
        if absolute is None:
            if href.startswith(_SKIP_SCHEMES) and not href.startswith("#"):
                del node.attrs["href"]
            continue
        node.attrs["href"] = absolute
        node.attrs["target"] = "_blank"
        node.attrs["rel"] = "noopener noreferrer"

    if tree.body is None:
        return ""

    # 整篇最终串上再过一遍 url()：<style> 的内容 selectolax 改不了，
    # 用正则在输出上处理是唯一可行的做法。
    return _rewrite_css_urls(tree.html or "", page_url)


async def fetch_page(url: str) -> tuple[str, str]:
    """抓取并改写。返回 (改写后的 html, 最终地址)。"""
    client = await _client_for_pages()
    result = await fetch(url, client=client, max_bytes=PAGE_MAX_BYTES)
    page = _decode(result.body, result.content_type)
    return rewrite_page(page, result.final_url), result.final_url


def sniff_resource_type(content_type: str, url: str) -> str | None:
    """子资源类型白名单。返回 None 表示不允许代理。"""
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared.startswith(RESOURCE_TYPES):
        return declared

    # 有的 CDN 什么都不给、或者一律 octet-stream，只能按扩展名认。
    # 扩展名优先于这两个含糊的声明，否则字体永远被当成二进制流。
    path = urlsplit(url).path
    suffix = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    guessed = {
        "woff": "font/woff",
        "woff2": "font/woff2",
        "ttf": "font/ttf",
        "otf": "font/otf",
        "eot": "application/vnd.ms-fontobject",
        "svg": "image/svg+xml",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
        "avif": "image/avif",
        "mp4": "video/mp4",
        "webm": "video/webm",
        "mp3": "audio/mpeg",
    }.get(suffix)
    if guessed is not None:
        return guessed

    if declared in RESOURCE_TYPE_EXACT:
        return declared or "application/octet-stream"
    return None


async def fetch_css(url: str) -> str | None:
    """抓样式表并把其中的 url() 改成代理地址。

    CSS 的 Content-Type 常写错（text/plain、application/octet-stream），
    所以这里不校验类型，只限体积。
    """
    client = await _client_for_pages()
    try:
        result = await fetch(url, client=client, max_bytes=CSS_MAX_BYTES)
    except (FetchError, ValueError) as exc:
        log.debug("样式表抓取失败 %s：%s", url, exc)
        return None
    css = _decode(result.body, result.content_type)
    return _rewrite_css_urls(css, result.final_url)


async def fetch_resource(url: str, *, referer: str | None = None) -> tuple[bytes, str] | None:
    """抓一个字体/音视频/图片。类型不在白名单内返回 None。"""
    client = await _client_for_pages()
    headers = {"Referer": referer} if referer else None
    try:
        result = await fetch(
            url, client=client, max_bytes=RESOURCE_MAX_BYTES, extra_headers=headers
        )
    except (FetchError, ValueError) as exc:
        log.debug("子资源抓取失败 %s：%s", url, exc)
        return None
    content_type = sniff_resource_type(result.content_type, result.final_url)
    if content_type is None:
        return None
    return result.body, content_type


__all__ = [
    "CSS_MAX_BYTES",
    "PAGE_CSP",
    "PAGE_MAX_BYTES",
    "RESOURCE_MAX_BYTES",
    "close_client",
    "fetch_css",
    "fetch_page",
    "fetch_resource",
    "rewrite_page",
    "sniff_resource_type",
]
