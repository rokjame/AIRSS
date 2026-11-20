"""嵌入播放器解析成直链。

重点不在"能不能解析成功"，而在**解析失败时不能瞎猜**：宁可返回 None 让
前端保留 iframe，也不要拼一个播不了的地址。
"""

from __future__ import annotations

import json

import httpx
import pytest

from airss.feed import video

EMBED = "https://www.bbc.com/ws/av-embeds/articles/cm7826g36xe5o/p0pncw09/zh-hant"

EMBED_PAGE = """
<html><head><meta property="og:image"
  content="ichef.bbci.co.uk/images/ic/$recipe/p0pncwxk.jpg"/></head>
<body><script id="__NEXT_DATA__" type="application/json">
{"data":{"mediaBlock":[
  {"model":{"versions":[{"versionId":"p0pncw0k","duration":550}],
            "imageUrl":"ichef.bbci.co.uk/images/ic/$recipe/p0pncwxk.jpg"}}
]}}
</script></body></html>
"""

HLS = "https://vod-hls.example.com/a/b/master.m3u8?__gda__=1_abc"
DASH = "https://vod-dash.example.com/a/b/master.mpd"


def _listing(**overrides: object) -> str:
    item = {
        "kind": "video",
        "connection": [
            {"transferFormat": "dash", "protocol": "https", "href": DASH},
            {"transferFormat": "hls", "protocol": "https", "href": HLS},
        ],
    }
    item.update(overrides)
    return json.dumps({"media": [{"kind": "thumbnails"}, item]})


@pytest.fixture(autouse=True)
def _clear_cache():
    video.clear_cache()
    yield
    video.clear_cache()


def make_client(routes: dict[str, tuple[int, str]]) -> httpx.AsyncClient:
    """routes 的键是 URL 里的一段特征串。"""

    def handler(request: httpx.Request) -> httpx.Response:
        key = str(request.url)
        for pattern, (status, body) in routes.items():
            if pattern in key:
                return httpx.Response(
                    status, content=body.encode("utf-8"),
                    headers={"content-type": "text/html; charset=utf-8"},
                )
        return httpx.Response(404, content=b"missing")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_resolves_bbc_embed_to_hls() -> None:
    client = make_client({"/ws/av-embeds/": (200, EMBED_PAGE), "mediaselector": (200, _listing())})
    stream = await video.resolve(EMBED, client=client)
    assert stream is not None
    assert stream.kind == "hls"
    assert stream.src == HLS
    assert stream.poster == "https://ichef.bbci.co.uk/images/ic/1024x576/p0pncwxk.jpg"


async def test_dash_connection_is_not_used() -> None:
    """只认 hls：DASH 要再引一个库，而两边的 CORS 都是开的。"""
    only_dash = json.dumps(
        {"media": [{"kind": "video", "connection": [
            {"transferFormat": "dash", "protocol": "https", "href": DASH}]}]}
    )
    client = make_client({"/ws/av-embeds/": (200, EMBED_PAGE), "mediaselector": (200, only_dash)})
    assert await video.resolve(EMBED, client=client) is None


async def test_http_connections_are_rejected() -> None:
    """混合内容会被浏览器直接拦掉，返回 http 地址等于给了个播不了的地址。"""
    insecure = json.dumps(
        {"media": [{"kind": "video", "connection": [
            {"transferFormat": "hls", "protocol": "http", "href": "http://x/a.m3u8"}]}]}
    )
    client = make_client({"/ws/av-embeds/": (200, EMBED_PAGE), "mediaselector": (200, insecure)})
    assert await video.resolve(EMBED, client=client) is None


async def test_thumbnail_connection_is_skipped() -> None:
    """缩略图条目 kind 是 thumbnails，取它得到的"视频"其实是一张图。"""
    listing = json.dumps({"media": [{"kind": "thumbnails", "connection": [
        {"transferFormat": "hls", "protocol": "https", "href": HLS}]}]})
    client = make_client({"/ws/av-embeds/": (200, EMBED_PAGE), "mediaselector": (200, listing)})
    assert await video.resolve(EMBED, client=client) is None


async def test_page_without_version_id_returns_none() -> None:
    client = make_client(
        {"/ws/av-embeds/": (200, "<html><body>没有版本信息</body></html>"),
         "mediaselector": (200, _listing())}
    )
    assert await video.resolve(EMBED, client=client) is None


async def test_non_bbc_embed_is_not_fetched() -> None:
    """不认识的站点直接返回 None，别把任意 URL 当成解析目标去抓。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"不该发请求：{request.url}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await video.resolve("https://example.com/embed/1", client=client) is None


async def test_malformed_json_listing_returns_none() -> None:
    client = make_client(
        {"/ws/av-embeds/": (200, EMBED_PAGE), "mediaselector": (200, "<html>404</html>")}
    )
    assert await video.resolve(EMBED, client=client) is None


async def test_fetch_failure_returns_none() -> None:
    client = make_client({"/ws/av-embeds/": (500, "boom")})
    assert await video.resolve(EMBED, client=client) is None


async def test_success_is_cached() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        body = EMBED_PAGE if "/ws/av-embeds/" in str(request.url) else _listing()
        return httpx.Response(200, content=body.encode("utf-8"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    first = await video.resolve(EMBED, client=client)
    second = await video.resolve(EMBED, client=client)
    assert first == second
    assert len(calls) == 2  # 嵌入页 + mediaselector 各一次，第二次全走缓存


async def test_failure_is_cached_too() -> None:
    """失败也缓存，否则一篇没有视频的文章每滚回来一次就重抓一次。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(404, content=b"nope")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await video.resolve(EMBED, client=client) is None
    assert await video.resolve(EMBED, client=client) is None
    assert len(calls) == 1


async def test_empty_src_returns_none_without_network() -> None:
    assert await video.resolve("") is None


async def test_cdn_url_itself_is_left_alone() -> None:
    """已经是直链的地址不必解析（将来若直接抓到 m3u8 就走这条路）。"""
    assert await video.resolve("https://vod-hls.example.com/a/master.m3u8") is None
