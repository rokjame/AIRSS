"""图片代理的 HTTP 层：权限、开关、代理响应头。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

from airss.config import Config
from airss.feed import media
from airss.feed.ssrf import SSRFError
from airss.main import create_app

STRONG = "a-long-enough-password"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest_asyncio.fixture(autouse=True)
def _reset_counter():
    media._total_bytes = None
    yield
    media._total_bytes = None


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


async def test_media_admin_endpoints_require_admin(client: httpx.AsyncClient) -> None:
    # 第一个注册者是 admin，先占位
    await register(client, "root@example.com")
    await register(client, "member@example.com")

    assert (await client.get("/api/media/stats")).status_code == 403
    assert (await client.put("/api/media/config", json={"enabled": True})).status_code == 403
    assert (await client.post("/api/media/prune")).status_code == 403


async def test_media_config_is_readable_by_members(client: httpx.AsyncClient) -> None:
    """阅读器要靠这个端点决定改不改写正文里的图片地址，所以普通用户也要能读。"""
    await register(client, "root@example.com")
    await register(client, "member@example.com")

    config = await client.get("/api/media/config")
    assert config.status_code == 200, config.text
    assert config.json() == {"enabled": False, "max_size_mb": 200, "max_age_days": 7}


async def test_media_config_roundtrip(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")

    saved = await client.put(
        "/api/media/config",
        json={"enabled": True, "max_size_mb": 512, "max_age_days": 30},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"enabled": True, "max_size_mb": 512, "max_age_days": 30}

    stats = await client.get("/api/media/stats")
    assert stats.status_code == 200, stats.text
    assert stats.json()["max_size_mb"] == 512
    assert stats.json()["file_count"] == 0


async def test_media_config_clamps_out_of_range(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")

    saved = await client.put(
        "/api/media/config", json={"max_size_mb": 99999, "max_age_days": 99999}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["max_size_mb"] == media.MAX_MAX_SIZE_MB
    assert saved.json()["max_age_days"] == media.MAX_MAX_AGE_DAYS


async def test_proxy_refuses_when_disabled(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")

    response = await client.get("/api/media/proxy", params={"url": "https://img.example.com/a.png"})
    assert response.status_code == 404
    assert response.json()["detail"] == "图片缓存未启用"


async def test_proxy_serves_cached_file(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    await register(client, "admin@example.com")
    await client.put("/api/media/config", json={"enabled": True})

    root = media.cache_root(client._transport.app.state.config.data_dir)  # type: ignore[attr-defined]
    target = media._path_of(root, "https://img.example.com/a.png", "png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(PNG)

    response = await client.get("/api/media/proxy", params={"url": "https://img.example.com/a.png"})
    assert response.status_code == 200, response.text
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_proxy_hides_ssrf_failure(client: httpx.AsyncClient, monkeypatch) -> None:
    """内网目标被拒时不能把原因回给浏览器——那等于一个端口扫描器。"""
    await register(client, "admin@example.com")
    await client.put("/api/media/config", json={"enabled": True})

    async def boom(*_args, **_kwargs):
        raise SSRFError("目标地址 127.0.0.1 指向内网或保留地址，已被拒绝")

    monkeypatch.setattr(media, "fetch_media", boom)

    response = await client.get("/api/media/proxy", params={"url": "http://127.0.0.1/a.png"})
    assert response.status_code == 404
    assert response.json()["detail"] == "图片不可用"


async def test_proxy_404_when_unreachable(client: httpx.AsyncClient, monkeypatch) -> None:
    await register(client, "admin@example.com")
    await client.put("/api/media/config", json={"enabled": True})

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(media, "fetch_media", nothing)

    response = await client.get("/api/media/proxy", params={"url": "https://img.example.com/x.png"})
    assert response.status_code == 404
    assert response.json()["detail"] == "图片不可用"


async def test_prune_reports_freed_bytes(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    await client.put("/api/media/config", json={"enabled": True, "max_age_days": 7})

    root = media.cache_root(client._transport.app.state.config.data_dir)  # type: ignore[attr-defined]
    target = media._path_of(root, "https://img.example.com/old.png", "png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(PNG)
    # 拨到 30 天前，确保过期
    import os
    import time

    old = time.time() - 30 * 86400
    os.utime(target, (old, old))

    pruned = await client.post("/api/media/prune")
    assert pruned.status_code == 200, pruned.text
    assert pruned.json()["freed_bytes"] == len(PNG)
    assert not target.exists()


async def test_video_endpoint_requires_login(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/media/video", params={"src": "https://www.bbc.com/ws/av-embeds/x/y"})
    assert response.status_code == 401


async def test_video_endpoint_reports_unplayable(client: httpx.AsyncClient, monkeypatch) -> None:
    """解析不出来时返回 available=false，前端据此保留 iframe，而不是报错。"""
    await register(client, "admin@example.com")

    async def nothing(*_args, **_kwargs):
        return None

    from airss.feed import video

    monkeypatch.setattr(video, "resolve", nothing)

    response = await client.get(
        "/api/media/video", params={"src": "https://example.com/embed/1"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"available": False, "kind": None, "src": None, "poster": None}


async def test_video_endpoint_returns_hls(client: httpx.AsyncClient, monkeypatch) -> None:
    from airss.feed import video

    await register(client, "admin@example.com")

    async def fake(*_args, **_kwargs):
        return video.VideoStream(kind="hls", src="https://cdn.example.com/m.m3u8", poster="https://cdn.example.com/p.jpg")

    monkeypatch.setattr(video, "resolve", fake)

    response = await client.get(
        "/api/media/video", params={"src": "https://www.bbc.com/ws/av-embeds/x/y"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "available": True,
        "kind": "hls",
        "src": "https://cdn.example.com/m.m3u8",
        "poster": "https://cdn.example.com/p.jpg",
    }

