"""源发现：从普通网页地址找出订阅源地址。"""

from __future__ import annotations

import httpx

from airss.feed.discovery import MAX_CANDIDATES, discover
from tests.fixtures_feeds import ATOM, HTML_PAGE, RSS_2
from tests.test_ssrf import fake_resolver

RESOLVER = fake_resolver({"example.com": ["93.184.216.34"], "blog.example.com": ["93.184.216.34"]})

SITE_WITH_LINK = """<!doctype html>
<html><head>
  <link rel="alternate" type="application/rss+xml" title="RSS" href="/feed.xml">
</head><body><h1>博客</h1></body></html>"""

SITE_WITH_ATOM = """<!doctype html>
<html><head>
  <link rel="alternate" type="application/atom+xml" href="https://example.com/atom.xml">
</head><body></body></html>"""

SITE_WITHOUT_LINK = """<!doctype html>
<html><head><title>无源站点</title></head><body><p>没有订阅入口</p></body></html>"""


def make_client(routes: dict[str, tuple[int, str, str]]):
    """routes: path → (status, body, content_type)。未命中的路径返回 404。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path or "/"
        if path in routes:
            status, body, content_type = routes[path]
            return httpx.Response(status, content=body.encode(), headers={"content-type": content_type})
        return httpx.Response(404, content=b"not found", headers={"content-type": "text/plain"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_address_that_is_a_feed_is_returned_directly():
    async with make_client({"/feed": (200, RSS_2, "application/rss+xml")}) as client:
        found = await discover("https://example.com/feed", client=client, resolver=RESOLVER)

    assert len(found) == 1
    assert found[0].via == "direct"
    assert found[0].url == "https://example.com/feed"
    assert found[0].entry_count >= 1


async def test_feed_declared_in_page_is_found():
    async with make_client(
        {
            "/": (200, SITE_WITH_LINK, "text/html"),
            "/feed.xml": (200, RSS_2, "application/rss+xml"),
        }
    ) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert [item.via for item in found] == ["link"]
    assert found[0].url == "https://example.com/feed.xml"


async def test_atom_link_with_absolute_href():
    async with make_client(
        {
            "/": (200, SITE_WITH_ATOM, "text/html"),
            "/atom.xml": (200, ATOM, "application/atom+xml"),
        }
    ) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert [item.url for item in found] == ["https://example.com/atom.xml"]


async def test_common_paths_are_tried_when_page_declares_nothing():
    async with make_client(
        {
            "/": (200, SITE_WITHOUT_LINK, "text/html"),
            "/rss.xml": (200, RSS_2, "application/rss+xml"),
        }
    ) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert len(found) == 1
    assert found[0].via == "path"
    assert found[0].url == "https://example.com/rss.xml"


async def test_page_without_any_feed_returns_empty():
    async with make_client({"/": (200, HTML_PAGE, "text/html")}) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert found == []


async def test_unreachable_site_returns_empty_not_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert found == []


async def test_invalid_url_returns_empty():
    assert await discover("mailto:a@b.com") == []
    assert await discover("   ") == []


async def test_declared_link_beats_guessed_path():
    """页面声明的地址优先于瞎猜，哪怕猜的那个也能解析。"""
    async with make_client(
        {
            "/": (200, SITE_WITH_LINK, "text/html"),
            "/feed.xml": (200, RSS_2, "application/rss+xml"),
            "/feed": (200, ATOM, "application/atom+xml"),
        }
    ) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    # 命中第一条线索后就停止猜路径，避免返回一堆无关候选
    assert [item.via for item in found] == ["link"]


async def test_html_served_as_xml_still_parses():
    """很多站点把 RSS 当 text/html 返回，不能按 content-type 拒绝。"""
    async with make_client({"/feed": (200, RSS_2, "text/html")}) as client:
        found = await discover("https://example.com/feed", client=client, resolver=RESOLVER)

    assert len(found) == 1
    assert found[0].via == "direct"


async def test_candidate_count_is_capped():
    paths = {f"/feed{i}.xml": (200, RSS_2, "application/rss+xml") for i in range(30)}
    links = "".join(
        f'<link rel="alternate" type="application/rss+xml" href="/feed{i}.xml">' for i in range(30)
    )
    async with make_client({"/": (200, f"<html><head>{links}</head></html>", "text/html"), **paths}) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert len(found) <= MAX_CANDIDATES


async def test_duplicate_hrefs_are_deduplicated():
    links = '<link rel="alternate" type="application/rss+xml" href="/feed.xml">' * 3
    async with make_client(
        {"/": (200, f"<html><head>{links}</head></html>", "text/html"),
         "/feed.xml": (200, RSS_2, "application/rss+xml")}
    ) as client:
        found = await discover("https://example.com/", client=client, resolver=RESOLVER)

    assert len(found) == 1
