import httpx
import pytest

from airss.feed.fetch import FetchError, fetch
from airss.feed.ssrf import SSRFError
from tests.fixtures_feeds import RSS_2
from tests.test_ssrf import PUBLIC, fake_resolver

RESOLVER = fake_resolver(
    {
        "example.com": ["93.184.216.34"],
        "cdn.example.com": ["93.184.216.35"],
    }
)


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


async def test_fetch_returns_body_and_headers():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=RSS_2.encode(),
            headers={"content-type": "application/rss+xml", "etag": '"abc"'},
        )

    async with client_for(handler) as client:
        result = await fetch("https://example.com/feed", client=client, resolver=RESOLVER)

    assert result.status == 200
    assert result.content_type == "application/rss+xml"
    assert result.etag == '"abc"'
    assert b"<title>Example Feed</title>" in result.body


async def test_oversized_content_length_is_rejected_before_reading():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x", headers={"content-length": str(50 * 1024 * 1024)})

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match="超过上限"):
            await fetch("https://example.com/feed", client=client, resolver=RESOLVER)


async def test_streaming_body_is_capped():
    """Content-Length 可以是假的，必须边读边数。"""

    def handler(request: httpx.Request) -> httpx.Response:
        async def body():
            for _ in range(100):
                yield b"x" * 1024

        return httpx.Response(200, content=body())

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match="超过上限"):
            await fetch(
                "https://example.com/feed", client=client, max_bytes=4096, resolver=RESOLVER
            )


async def test_redirect_to_private_address_is_blocked():
    """这是绕过 SSRF 校验最常见的方法。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8080/admin"})
        return httpx.Response(200, content=b"secret")

    async with client_for(handler) as client:
        with pytest.raises(SSRFError):
            await fetch("https://example.com/feed", client=client, resolver=RESOLVER)


async def test_redirect_to_public_address_is_followed():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "example.com":
            return httpx.Response(301, headers={"location": "https://cdn.example.com/feed"})
        return httpx.Response(200, content=b"ok")

    async with client_for(handler) as client:
        result = await fetch("https://example.com/feed", client=client, resolver=RESOLVER)

    assert result.final_url == "https://cdn.example.com/feed"
    assert result.body == b"ok"


async def test_too_many_redirects_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": str(request.url) + "?again=1"})

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match="重定向次数"):
            await fetch("https://example.com/feed", client=client, max_redirects=3, resolver=RESOLVER)


async def test_304_returns_empty_body():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("if-none-match") == '"abc"'
        return httpx.Response(304)

    async with client_for(handler) as client:
        result = await fetch("https://example.com/feed", client=client, etag='"abc"', resolver=RESOLVER)

    assert result.status == 304
    assert result.body == b""


@pytest.mark.parametrize(
    "status,fragment",
    [
        (403, "拒绝访问"),
        (404, "不存在"),
        (429, "限流"),
        (500, "服务器错误"),
    ],
)
async def test_error_statuses_have_readable_messages(status: int, fragment: str):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match=fragment):
            await fetch("https://example.com/feed", client=client, resolver=RESOLVER)


async def test_connect_error_is_translated():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope")

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match="无法建立连接"):
            await fetch("https://example.com/feed", client=client, resolver=RESOLVER)


async def test_timeout_is_translated():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    async with client_for(handler) as client:
        with pytest.raises(FetchError, match="超时"):
            await fetch("https://example.com/feed", client=client, resolver=RESOLVER)
