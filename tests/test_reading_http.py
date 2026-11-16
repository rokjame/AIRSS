"""阅读统计与阅读报告的 HTTP 层。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

from airss.ai import service as ai_service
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


async def test_stats_requires_login(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/reading/stats")).status_code == 401
    assert (await client.post("/api/reading/report", json={})).status_code == 401


async def test_stats_of_fresh_user_is_empty(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    response = await client.get("/api/reading/stats", params={"period": "week"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period"] == "week"
    assert body["reads"] == 0
    assert body["articles"] == 0
    assert body["series"] == []
    assert body["by_hour"] == [0] * 24
    assert body["can_navigate"] is True


async def test_stats_rejects_unknown_period(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    response = await client.get("/api/reading/stats", params={"period": "day"})
    assert response.status_code == 400
    assert "统计周期" in response.json()["detail"]


async def test_stats_rejects_negative_offset(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    response = await client.get("/api/reading/stats", params={"offset": -1})
    assert response.status_code == 422


async def test_stats_rejects_out_of_range_timezone(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    response = await client.get("/api/reading/stats", params={"tz_minutes": 1000})
    assert response.status_code == 422


async def test_report_requires_configured_ai(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    response = await client.post("/api/reading/report", json={"period": "week"})
    assert response.status_code == 503
    assert "AI" in response.json()["detail"]


async def test_report_rejects_thin_history(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    await register(client, "reader@example.com")

    async def fake_service(db, box, *, now):  # noqa: ANN001
        class _S:
            configured = True

        return _S()

    monkeypatch.setattr(ai_service, "service_for", fake_service)

    response = await client.post("/api/reading/report", json={"period": "week"})
    assert response.status_code == 400
    assert "不足两篇" in response.json()["detail"]


async def test_report_creates_job_when_enough_articles(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    import airss.api.reading_routes as reading_routes

    await register(client, "reader@example.com")

    async def fake_service(db, box, *, now):  # noqa: ANN001
        class _S:
            configured = True

        return _S()

    monkeypatch.setattr(ai_service, "service_for", fake_service)
    spawned: list[dict[str, object]] = []

    def fake_spawn(db, **kwargs):  # noqa: ANN001
        spawned.append(kwargs)
        return None

    monkeypatch.setattr(reading_routes.ai_report, "spawn", fake_spawn)

    response = await client.post(
        "/api/reading/report", json={"period": "week", "article_ids": [1, 2]}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "reading_report"
    assert body["status"] == "pending"
    assert body["total"] == 2
    assert spawned and spawned[0]["article_ids"] == [1, 2]
