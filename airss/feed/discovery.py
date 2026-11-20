"""订阅源发现：给一个普通网站地址，找出它背后的 RSS/Atom 地址。

用户最常见的失败不是"源坏了"，而是"我贴的是首页，不是源地址"。让用户
自己去按 F12 找 `<link rel="alternate">` 是不现实的，所以这里把四条
线索依次走一遍：

1. 贴进来的地址本身就是源 → 直接返回
2. 首页 `<link rel="alternate" type="application/rss+xml">`（最权威）
3. 常见的固定路径（/feed、/rss.xml、/atom.xml …）
4. 页面里指向同类站点的外链（友链/社交）→ 只做一层，不递归

每一步都必须**真的解析一次**才算命中。只看 content-type 会误判：很多
RSS 服务用 `text/html` 返回 XML，也有站点把 404 页面写成 200。
不做递归是因为"从 A 站跳到 B 站再跳回 A 站"会让一次点击变成几十个请求，
而其中绝大多数对用户毫无意义。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from airss.feed.fetch import fetch
from airss.feed.model import FeedFormatError, ParsedFeed
from airss.feed.source import TYPE_RSS, ParseRequest, build_source
from airss.feed.urls import URLError, fetchable_url, normalize_url

log = logging.getLogger(__name__)

# 一次最多探测这么多个候选地址。上限存在的意义是控制总耗时：
# 每个候选都是一次完整抓取，20 个候选串行能跑一分多钟。
MAX_CANDIDATES = 12
MAX_CONCURRENT = 4
# 单个候选的抓取不额外限时，fetch 自己有 60 秒总上限；
# 但整轮发现要在合理时间内收敛，所以并发上限比候选数更关键。

# 常见源路径。顺序按命中率排，命中一个就够——同一站点通常只有一套。
COMMON_PATHS = (
    "/feed",
    "/rss",
    "/rss.xml",
    "/feed.xml",
    "/atom.xml",
    "/index.xml",
    "/feeds/posts/default",
    "/?feed=rss2",
    "/feed/",
    "/blog/feed",
)

# 页面里这些属性可能藏着源地址
_FEED_TYPES = (
    "application/rss+xml",
    "application/atom+xml",
    "application/feed+json",
    "application/xml",
    "text/xml",
)


@dataclass(frozen=True)
class Candidate:
    url: str
    title: str
    entry_count: int
    # 来源：direct=贴的地址本身，link=页面声明的，path=猜的常见路径
    via: str

    def to_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "title": self.title,
            "entry_count": self.entry_count,
            "via": self.via,
        }


async def discover(
    raw_url: str,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: object = None,
) -> list[Candidate]:
    """返回按可信度排序的候选源。找不到时返回空列表，不抛异常。

    抓取失败也返回空列表：用户问的是"这个站有没有源"，网络不通就是没有
    答案，让界面显示"未找到"比抛一个技术错误更有用。
    """
    text = (raw_url or "").strip()
    if not text:
        return []
    try:
        target = fetchable_url(text)
    except URLError:
        return []

    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(follow_redirects=False)

    try:
        return await _discover(client, target, resolver)
    finally:
        if own_client:
            await client.aclose()


async def _discover(
    client: httpx.AsyncClient,
    target: str,
    resolver: object,
) -> list[Candidate]:
    found: list[Candidate] = []
    seen: set[str] = set()

    def _add(candidate: Candidate) -> None:
        # 按规范化形式去重，但对外保留原始协议（见 `_candidate`）。
        try:
            key = normalize_url(candidate.url)
        except URLError:
            key = candidate.url
        if key in seen:
            return
        seen.add(key)
        found.append(candidate)

    # 第一步：地址本身就是源
    direct, page_html, page_url = await _probe(client, target, resolver)
    if direct is not None:
        _add(_candidate(target, direct, "direct"))
        return found

    if page_html is None:
        return found

    # 第二步：页面里声明的源地址
    base = page_url or target
    declared = _links_in_html(page_html, base)
    results = await _probe_many(client, declared, resolver)
    for url, parsed in results:
        _add(_candidate(url, parsed, "link"))

    # 第三步：常见路径。只在前两步都没找到时才试，省掉绝大多数无用请求。
    if not found:
        guessed = [urljoin(base, path) for path in COMMON_PATHS]
        results = await _probe_many(client, guessed, resolver)
        for url, parsed in results:
            _add(_candidate(url, parsed, "path"))

    return found[:MAX_CANDIDATES]


def _candidate(url: str, parsed: ParsedFeed, via: str) -> Candidate:
    """把探测命中的地址包装成候选。

    返回的 `url` 保留原协议：用户点「订阅」后这个地址会被原样提交给添加
    接口，改成 https 会让自建的 HTTP 源在下一步又失败一次。去重仍然按
    规范化后的形式做（见 `_discover` 里的 `seen`）。
    """
    try:
        target = fetchable_url(url)
    except URLError:
        target = url
    return Candidate(
        url=target,
        title=parsed.title or target,
        entry_count=len(parsed.entries),
        via=via,
    )


async def _probe(
    client: httpx.AsyncClient,
    url: str,
    resolver: object,
) -> tuple[ParsedFeed | None, str | None, str | None]:
    """抓一次并尝试按 RSS 解析。

    返回 (解析结果, 页面 HTML, 最终 URL)。解析成功时只填第一项；
    失败但拿到了 HTML 时填后两项，交给调用方去找 `<link>`。
    """
    try:
        result = await fetch(url, client=client, resolver=resolver)
    except Exception:  # noqa: BLE001 - 探测失败是常态，不是异常路径
        return None, None, None

    if result.status == 304 or not result.body:
        return None, None, None

    source = build_source(TYPE_RSS)
    try:
        parsed = source.parse(
            ParseRequest(body=result.body, content_type=result.content_type, url=result.final_url),
            {},
        )
    except FeedFormatError:
        parsed = None

    if parsed is not None and parsed.entries:
        return parsed, None, result.final_url

    # 解析不出条目就当作普通网页。不按 content-type 判断是因为它经常是错的。
    text = _decode_body(result.body, result.content_type)
    if text is None:
        return None, None, None
    return None, text, result.final_url


def _decode_body(body: bytes, content_type: str) -> str | None:
    from airss.feed.content import _decode

    try:
        return _decode(body, content_type)
    except Exception:  # noqa: BLE001 - 解码失败时放弃这一层线索
        return None


async def _probe_many(
    client: httpx.AsyncClient,
    urls: list[str],
    resolver: object,
) -> list[tuple[str, ParsedFeed]]:
    """并发探测一批地址，结果按传入顺序返回以保持可信度排序。"""
    if not urls:
        return []

    semaphore = asyncio.Semaphore(MAX_CONCURRENT)

    async def _one(target: str) -> tuple[str, ParsedFeed | None]:
        async with semaphore:
            parsed, _html, _final = await _probe(client, target, resolver)
            return target, parsed

    outcomes = await asyncio.gather(
        *(_one(url) for url in urls[: MAX_CANDIDATES * 2]), return_exceptions=True
    )

    hits: list[tuple[str, ParsedFeed]] = []
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            continue
        url, parsed = outcome
        if parsed is not None:
            hits.append((url, parsed))
    return hits


def _links_in_html(html: str, base_url: str) -> list[str]:
    """找出页面里声明的源地址。

    用 selectolax（项目已经在用的解析器）而不是正则：属性大小写、单双引号、
    无引号写法在真实页面里都有，正则很容易漏掉其中一种。
    """
    from selectolax.lexbor import LexborHTMLParser

    try:
        tree = LexborHTMLParser(html)
    except Exception:  # noqa: BLE001 - 解析失败就当页面没线索
        return []

    links: list[str] = []
    seen: set[str] = set()

    def _push(href: str | None) -> None:
        if not href:
            return
        lowered = href.strip().lower()
        if not lowered or lowered.startswith(("data:", "javascript:", "#")):
            return
        absolute = urljoin(base_url, href.strip())
        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)

    # 最权威：页面自己声明的源
    for node in tree.css("link[rel]"):
        rel = (node.attributes.get("rel") or "").lower()
        if "alternate" not in rel:
            continue
        type_ = (node.attributes.get("type") or "").lower()
        if type_ and not any(type_.startswith(t) for t in _FEED_TYPES):
            continue
        _push(node.attributes.get("href"))

    # 兜底：老站点只把入口写成普通链接
    for node in tree.css("a[href]"):
        href = (node.attributes.get("href") or "").lower()
        if any(href.endswith(ext) for ext in (".rss", ".atom", ".xml")):
            _push(node.attributes.get("href"))
        elif href.rstrip("/").endswith(("/feed", "/rss", "/atom")):
            _push(node.attributes.get("href"))

    return links


def _host_of(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


__all__ = ["Candidate", "COMMON_PATHS", "MAX_CANDIDATES", "discover"]
