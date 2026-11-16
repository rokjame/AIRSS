"""存储清理的 HTTP 层：只有 admin 能动，配置能往返。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

from airss.config import Config
from airss.main import create_app

STRONG = "a-long-enough-password"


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


async def test_cleanup_requires_admin(client: httpx.AsyncClient) -> None:
    # 第一个注册者会成为 admin，所以先把它占位掉，再注册的人才是成员
    await register(client, "root@example.com")
    await register(client, "member@example.com")

    assert (await client.get("/api/storage/cleanup")).status_code == 403
    assert (await client.post("/api/storage/cleanup/run")).status_code == 403
    assert (
        await client.put("/api/storage/cleanup", json={"enabled": True})
    ).status_code == 403


async def test_cleanup_config_roundtrip(client: httpx.AsyncClient) -> None:
    # 第一个注册者即 admin，不必再提权
    await register(client, "admin@example.com")

    initial = await client.get("/api/storage/cleanup")
    assert initial.status_code == 200, initial.text
    body = initial.json()
    assert body["config"]["enabled"] is False
    assert body["config"]["content_retention_days"] == 30
    assert body["config"]["article_retention_days"] == 0
    assert body["cleanable_contents"] == 0
    assert body["last_report"] is None

    saved = await client.put(
        "/api/storage/cleanup",
        json={"enabled": True, "content_retention_days": 7, "article_retention_days": 365},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "enabled": True,
        "content_retention_days": 7,
        "article_retention_days": 365,
    }

    again = await client.get("/api/storage/cleanup")
    assert again.json()["config"]["content_retention_days"] == 7


async def test_cleanup_rejects_out_of_range(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")

    too_long = await client.put(
        "/api/storage/cleanup", json={"content_retention_days": 99999}
    )
    assert too_long.status_code == 422
    negative = await client.put(
        "/api/storage/cleanup", json={"article_retention_days": -1}
    )
    assert negative.status_code == 422


async def test_preview_then_run(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    db = client._transport.app.state.db  # type: ignore[attr-defined]

    # 造一篇 100 天前、正文是补抓来的文章
    await db.execute(
        "INSERT INTO feeds (url_normalized, url, title, source_type, source_config, "
        "visibility, created_at) VALUES ('x', 'https://e.com/f', '源', 'rss', '{}', 'public', ?)",
        ("2026-01-01T00:00:00.000000Z",),
    )
    feed_id = int((await db.fetch_one("SELECT id FROM feeds"))["id"])  # type: ignore[index]
    await db.execute(
        "INSERT INTO articles (feed_id, unique_id, title, published_at, fetched_at) "
        "VALUES (?, 'u1', 't', '2020-01-01T00:00:00.000000Z', '2020-01-01T00:00:00.000000Z')",
        (feed_id,),
    )
    article_id = int((await db.fetch_one("SELECT id FROM articles"))["id"])  # type: ignore[index]
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '<p>正文</p>', '正文', 'fetch', '2020-01-01T00:00:00.000000Z')",
        (article_id,),
    )

    await client.put("/api/storage/cleanup", json={"enabled": True, "content_retention_days": 30})

    preview = await client.post("/api/storage/cleanup/preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    assert preview.json()["cleanable_contents"] == 1
    assert preview.json()["contents_deleted"] == 0

    done = await client.post("/api/storage/cleanup/run")
    assert done.status_code == 200, done.text
    assert done.json()["contents_deleted"] == 1

    after = await client.get("/api/storage/cleanup")
    assert after.json()["cleanable_contents"] == 0
    assert after.json()["last_report"]["contents_deleted"] == 1
