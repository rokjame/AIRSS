"""原网页模式的 HTTP 层：鉴权、CSP 头、类型白名单、错误不泄露。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.config import Config
from airss.feed import webpage
from airss.feed.ssrf import SSRFError
from airss.main import create_app

STRONG = "a-long-enough-password"
PAGE = (
    '<html><head><link rel="stylesheet" href="/s.css"><script src="/a.js"></script></head>'
    '<body onload="x()"><p>正文</p><img src="/i.png"></body></html>'
)


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    config = Config(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "no-static",
        cookie_secure=False,
    )
    app = create_app(config)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def register(client: httpx.AsyncClient, email: str) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def test_webpage_endpoints_require_login(client: httpx.AsyncClient) -> None:
    """匿名访问等于把本站变成免费代理，必须挡住。"""
    assert (await client.get("/api/webpage/proxy", params={"url": "https://x/a"})).status_code == 401
    assert (await client.get("/api/webpage/css", params={"url": "https://x/a.css"})).status_code == 401
    assert (
        await client.get("/api/webpage/resource", params={"url": "https://x/a.woff2"})
    ).status_code == 401


async def test_proxy_returns_sanitized_page_with_csp(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    await register(client, "admin@example.com")

    async def fake_page(url: str) -> tuple[str, str]:
        return webpage.rewrite_page(PAGE, url), url

    monkeypatch.setattr(webpage, "fetch_page", fake_page)

    response = await client.get("/api/webpage/proxy", params={"url": "https://example.com/p"})
    assert response.status_code == 200, response.text
    assert response.headers["content-security-policy"] == webpage.PAGE_CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    body = response.text
    assert "<script" not in body.lower()
    assert "onload=" not in body.lower()
    assert "/api/media/proxy?url=https%3A%2F%2Fexample.com%2Fi.png" in body


async def test_proxy_hides_ssrf_details(client: httpx.AsyncClient, monkeypatch) -> None:
    await register(client, "admin@example.com")

    async def boom(url: str):
        raise SSRFError("目标地址 127.0.0.1 指向内网或保留地址，已被拒绝")

    monkeypatch.setattr(webpage, "fetch_page", boom)

    response = await client.get("/api/webpage/proxy", params={"url": "http://127.0.0.1/a"})
    assert response.status_code == 404
    assert response.json()["detail"] == "页面不可用"
    assert "127.0.0.1" not in response.text


async def test_css_returns_text_css(client: httpx.AsyncClient, monkeypatch) -> None:
    await register(client, "admin@example.com")

    async def fake_css(url: str) -> str:
        return ".a{background:url(/api/webpage/resource?url=x)}"

    monkeypatch.setattr(webpage, "fetch_css", fake_css)

    response = await client.get("/api/webpage/css", params={"url": "https://example.com/a.css"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/css")


async def test_css_missing_returns_404(client: httpx.AsyncClient, monkeypatch) -> None:
    await register(client, "admin@example.com")

    async def nothing(url: str) -> None:
        return None

    monkeypatch.setattr(webpage, "fetch_css", nothing)

    response = await client.get("/api/webpage/css", params={"url": "https://example.com/a.css"})
    assert response.status_code == 404
    assert response.json()["detail"] == "样式表不可用"


async def test_resource_serves_bytes(client: httpx.AsyncClient, monkeypatch) -> None:
    await register(client, "admin@example.com")

    async def fake_resource(url: str, *, referer: str | None = None):
        return b"wOF2data", "font/woff2"

    monkeypatch.setattr(webpage, "fetch_resource", fake_resource)

    response = await client.get("/api/webpage/resource", params={"url": "https://x/a.woff2"})
    assert response.status_code == 200, response.text
    assert response.content == b"wOF2data"
    assert response.headers["content-type"] == "font/woff2"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_resource_rejects_non_whitelisted_type(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    """HTML 被当作子资源返回就等于开了同源任意页代理。"""
    await register(client, "admin@example.com")

    async def fake_resource(url: str, *, referer: str | None = None):
        return None

    monkeypatch.setattr(webpage, "fetch_resource", fake_resource)

    response = await client.get("/api/webpage/resource", params={"url": "https://x/a.html"})
    assert response.status_code == 404
    assert response.json()["detail"] == "资源不可用"
