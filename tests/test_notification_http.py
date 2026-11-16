"""应用内通知的 HTTP 层。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest_asyncio
from fastapi import FastAPI

from airss.config import Config
from airss.main import create_app
from airss.reader import activity

STRONG = "a-long-enough-password"
NOW = datetime(2026, 3, 11, 9, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    config = Config(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "no-static",
        cookie_secure=False,
    )
    application = create_app(config)
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def register(client: httpx.AsyncClient, email: str) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def seed(app: FastAPI, user_id: int, count: int, *, kind: str | None = None) -> None:
    for index in range(count):
        await activity.record(
            app.state.db,
            user_ids=[user_id],
            kind=kind or activity.KIND_FEED_FAILURE,
            level=activity.LEVEL_WARNING,
            title=f"第 {index} 条",
            detail="连接超时",
            link="/subscriptions",
            now=NOW,
        )


async def test_notifications_require_login(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/notifications")).status_code == 401
    assert (await client.get("/api/notifications/unread")).status_code == 401
    assert (await client.post("/api/notifications/read", json={})).status_code == 401
    assert (await client.delete("/api/notifications")).status_code == 401


async def test_empty_inbox(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")
    response = await client.get("/api/notifications")
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "next_cursor": None, "unread": 0}
    assert (await client.get("/api/notifications/unread")).json() == {"unread": 0}


async def test_list_and_mark_read(app: FastAPI, client: httpx.AsyncClient) -> None:
    user_id = await register(client, "reader@example.com")
    await seed(app, user_id, 3)

    body = (await client.get("/api/notifications")).json()
    assert body["unread"] == 3
    assert [item["title"] for item in body["items"]] == ["第 2 条", "第 1 条", "第 0 条"]
    entry = body["items"][0]
    assert entry["level"] == "warning"
    assert entry["detail"] == "连接超时"
    assert entry["link"] == "/subscriptions"
    assert entry["read"] is False

    response = await client.post("/api/notifications/read", json={"ids": [entry["id"]]})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 1, "unread": 2}


async def test_mark_all_read_when_ids_omitted(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    user_id = await register(client, "reader@example.com")
    await seed(app, user_id, 4, kind=activity.KIND_CLEANUP)

    response = await client.post("/api/notifications/read", json={})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 4, "unread": 0}


async def test_empty_ids_marks_nothing(app: FastAPI, client: httpx.AsyncClient) -> None:
    """传空数组是「没选中任何一条」，不能当成全部已读。"""
    user_id = await register(client, "reader@example.com")
    await seed(app, user_id, 1, kind=activity.KIND_CLEANUP)

    response = await client.post("/api/notifications/read", json={"ids": []})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 0, "unread": 1}


async def test_unread_only_and_pagination(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    user_id = await register(client, "reader@example.com")
    await seed(app, user_id, 5, kind=activity.KIND_CLEANUP)

    first = (await client.get("/api/notifications", params={"limit": 2})).json()
    assert len(first["items"]) == 2
    assert first["next_cursor"] is not None

    second = (
        await client.get(
            "/api/notifications", params={"limit": 2, "cursor": first["next_cursor"]}
        )
    ).json()
    assert len(second["items"]) == 2
    first_ids = {item["id"] for item in first["items"]}
    assert first_ids.isdisjoint({item["id"] for item in second["items"]})

    await client.post(
        "/api/notifications/read", json={"ids": [first["items"][0]["id"]]}
    )
    unread = (
        await client.get("/api/notifications", params={"unread_only": True})
    ).json()
    assert len(unread["items"]) == 4
    assert all(item["read"] is False for item in unread["items"])


async def test_notifications_are_scoped_to_the_reader(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    alice = await register(client, "alice@example.com")
    await seed(app, alice, 1)
    await client.post("/api/auth/logout")

    await register(client, "bob@example.com")
    body = (await client.get("/api/notifications")).json()
    assert body["items"] == []
    assert body["unread"] == 0


async def test_clear_removes_history(app: FastAPI, client: httpx.AsyncClient) -> None:
    user_id = await register(client, "reader@example.com")
    await seed(app, user_id, 2, kind=activity.KIND_CLEANUP)

    response = await client.delete("/api/notifications")
    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 2}
    assert (await client.get("/api/notifications")).json()["unread"] == 0


async def test_invalid_parameters_are_rejected(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")
    assert (await client.get("/api/notifications", params={"limit": 0})).status_code == 422
    assert (
        await client.get("/api/notifications", params={"limit": 500})
    ).status_code == 422
    assert (await client.get("/api/notifications", params={"cursor": 0})).status_code == 422
    response = await client.post("/api/notifications/read", json={"ids": "all"})
    assert response.status_code == 422
