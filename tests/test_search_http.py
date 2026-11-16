"""语义检索与内容增强的 HTTP 层测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.api import search_routes
from airss.config import Config
from airss.main import create_app
from airss.ai.config import ModelSettings
from airss.search import enrich
from tests.test_search import unit

STRONG = "a-long-enough-password"
MODEL = "text-embedding-3-small"


class FakeEmbeddingProvider:
    def __init__(self, vector: list[float]) -> None:
        self.vector = vector
        self.queries: list[str] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.queries.extend(texts)
        return [self.vector for _ in texts]


class BoomProvider:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        from airss.ai.types import ProviderError

        raise ProviderError("上游挂了")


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


async def login_admin(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": "admin@example.com", "password": STRONG}
    )
    assert response.status_code == 201


async def login_member(client: httpx.AsyncClient) -> None:
    """注册第二个用户（调用方须已登录过 admin 并登出）。"""
    response = await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )
    assert response.status_code == 201


def db_of(client: httpx.AsyncClient):
    return client._transport.app.state.db  # type: ignore[attr-defined]


async def configure_embedding(client: httpx.AsyncClient) -> None:
    response = await client.put(
        "/api/admin/ai/config",
        json={
            "provider": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
            "models": {"default": "gpt-4o-mini", "embedding": MODEL},
        },
    )
    assert response.status_code == 200, response.text


def seed_articles(client: httpx.AsyncClient) -> list[int]:
    """直接往库里塞两个源、若干文章并让管理员订阅。"""
    db = db_of(client)
    now = "2026-01-01T00:00:00.000000Z"
    row = db.write_conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
    user_id = int(row["id"])

    ids: list[int] = []
    for index, (url, titles) in enumerate(
        [
            ("https://a.example/feed", ["数据库并发写入", "厨艺心得"]),
            ("https://b.example/feed", ["前端构建优化"]),
        ]
    ):
        feed_row = db.write_conn.execute(
            """
            INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)
            VALUES (?, ?, ?, 'rss', 'public', ?) RETURNING id
            """,
            (url, url, f"源{index}", now),
        ).fetchone()
        feed_id = int(feed_row["id"])
        db.write_conn.execute(
            "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
            " VALUES (?, ?, '', 0, ?, ?)",
            (user_id, feed_id, len(titles), now),
        )
        for title in titles:
            article_row = db.write_conn.execute(
                """
                INSERT INTO articles (feed_id, unique_id, title, summary, published_at, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?) RETURNING id
                """,
                (feed_id, f"{url}:{title}", title, f"{title} 摘要", now, now),
            ).fetchone()
            ids.append(int(article_row["id"]))
    db.write_conn.commit()
    return ids


def embed_vectors(
    client: httpx.AsyncClient, article_ids: list[int], table: dict[str, list[float]]
) -> None:
    """直接写向量，跳过 AI 调用。"""
    from airss.search import vectors

    db = db_of(client)
    for article_id in article_ids:
        row = db.write_conn.execute(
            "SELECT title FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
        title = str(row["title"])
        vector = next((v for k, v in table.items() if k in title), unit(0, 0, 1))
        blob, dim = vectors.to_blob(vector)
        db.write_conn.execute(
            "INSERT INTO article_vectors (article_id, embedding, dim, embedding_model, created_at)"
            f" VALUES (?, ?, ?, '{MODEL}', '2026-01-01T00:00:00.000000Z')",
            (article_id, blob, dim),
        )
    db.write_conn.commit()


@pytest.mark.asyncio
async def test_status_reports_disabled_without_embedding(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/search/status")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert "向量" in body["reason"]


@pytest.mark.asyncio
async def test_search_disabled_returns_200(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/search", params={"q": "数据库"})
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["hits"] == []


@pytest.mark.asyncio
async def test_empty_query_returns_empty_without_calling_provider(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure_embedding(client)
    provider = FakeEmbeddingProvider(unit(1, 0, 0))

    async def fake_setup(db, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config

        return ai_config.AiConfig(models=ModelSettings(embedding=MODEL)), provider  # type: ignore[arg-type]

    monkeypatch.setattr(search_routes, "embedding_setup", fake_setup)

    response = await client.get("/api/search", params={"q": "   "})
    assert response.status_code == 200
    assert response.json()["hits"] == []
    assert provider.queries == []


@pytest.mark.asyncio
async def test_search_returns_ranked_hits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure_embedding(client)
    ids = seed_articles(client)
    embed_vectors(
        client,
        ids,
        {"数据库": unit(1, 0, 0), "厨艺": unit(0, 1, 0), "前端": unit(0, 0, 1)},
    )

    provider = FakeEmbeddingProvider(unit(1, 0, 0))

    async def fake_setup(db, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config

        return ai_config.AiConfig(models=ModelSettings(embedding=MODEL)), provider  # type: ignore[arg-type]

    monkeypatch.setattr(search_routes, "embedding_setup", fake_setup)

    response = await client.get("/api/search", params={"q": "数据库", "min_score": 0.5})
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["hits"]
    assert body["hits"][0]["article_id"] == ids[0]
    assert body["hits"][0]["title"] == "数据库并发写入"
    assert provider.queries == ["数据库"]


@pytest.mark.asyncio
async def test_search_excludes_other_users_articles(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure_embedding(client)
    ids = seed_articles(client)
    embed_vectors(client, ids, {"数据库": unit(1, 0, 0)})

    provider = FakeEmbeddingProvider(unit(1, 0, 0))

    async def fake_setup(db, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config

        return ai_config.AiConfig(models=ModelSettings(embedding=MODEL)), provider  # type: ignore[arg-type]

    monkeypatch.setattr(search_routes, "embedding_setup", fake_setup)

    # 第二个用户没有任何订阅
    await client.post("/api/auth/logout")
    await login_member(client)
    response = await client.get("/api/search", params={"q": "数据库", "min_score": -1})
    assert response.status_code == 200
    assert response.json()["hits"] == []


@pytest.mark.asyncio
async def test_search_maps_provider_failure_to_502(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure_embedding(client)

    async def fake_setup(db, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config

        return ai_config.AiConfig(models=ModelSettings(embedding=MODEL)), BoomProvider()  # type: ignore[arg-type]

    monkeypatch.setattr(search_routes, "embedding_setup", fake_setup)

    response = await client.get("/api/search", params={"q": "数据库"})
    assert response.status_code == 502
    assert "向量服务不可用" in response.json()["detail"]


@pytest.mark.asyncio
async def test_events_require_embedding_config(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/search/events")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["groups"] == []


@pytest.mark.asyncio
async def test_tags_scoped_and_deletable(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client)
    await enrich.save_extraction(
        db_of(client),
        article_id=ids[0],
        extraction=enrich.Extraction(tags=["数据库", "并发"], entities=[]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    response = await client.get("/api/search/tags")
    assert response.status_code == 200
    tags = {item["tag"]: item["count"] for item in response.json()}
    assert tags == {"数据库": 1, "并发": 1}

    delete = await client.delete(f"/api/search/tags/{ids[0]}/数据库")
    assert delete.status_code == 204

    again = await client.get("/api/search/tags")
    assert {item["tag"] for item in again.json()} == {"并发"}


@pytest.mark.asyncio
async def test_delete_unknown_tag_returns_404(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client)
    response = await client.delete(f"/api/search/tags/{ids[0]}/不存在")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_delete_tag_on_foreign_article_returns_404(client: httpx.AsyncClient) -> None:
    """别人私有源里的文章，连标签接口都不该确认它存在。"""
    await login_admin(client)
    ids = seed_articles(client)
    db = db_of(client)

    await client.post("/api/auth/logout")
    await login_member(client)
    row = db.write_conn.execute(
        "SELECT feed_id FROM articles WHERE id = ?", (ids[0],)
    ).fetchone()
    db.write_conn.execute(
        "UPDATE feeds SET visibility = 'private', owner_id = 2 WHERE id = ?",
        (int(row["feed_id"]),),
    )
    db.write_conn.commit()

    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/login", json={"email": "admin@example.com", "password": STRONG}
    )

    response = await client.delete(f"/api/search/tags/{ids[0]}/任意")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_entity_timeline_endpoint(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client)
    db = db_of(client)
    await enrich.save_extraction(
        db,
        article_id=ids[0],
        extraction=enrich.Extraction(tags=[], entities=[("SQLite", "product")]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    entity_id = int(db.write_conn.execute("SELECT id FROM entities LIMIT 1").fetchone()["id"])

    response = await client.get(f"/api/search/entities/{entity_id}/timeline")
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    assert items[0]["article_id"] == ids[0]


@pytest.mark.asyncio
async def test_related_article_endpoint(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client)
    embed_vectors(client, ids, {"数据库": unit(1, 0, 0), "前端": unit(1, 0.1, 0)})

    response = await client.get(f"/api/search/articles/{ids[0]}/related")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False  # 没配向量模型时降级
    assert body["items"] == []


@pytest.mark.asyncio
async def test_related_article_404_for_unknown_id(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/search/articles/99999/related")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_anonymous_cannot_search(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/search", params={"q": "x"})).status_code == 401
    assert (await client.get("/api/search/tags")).status_code == 401
    assert (await client.get("/api/search/status")).status_code == 401


@pytest.mark.asyncio
async def test_member_cannot_change_event_threshold(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    await client.post("/api/auth/logout")
    await login_member(client)
    response = await client.post("/api/search/settings", json={"threshold": 0.9})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_change_event_threshold(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.post("/api/search/settings", json={"threshold": 0.92})
    assert response.status_code == 200
    assert response.json()["event_threshold"] == pytest.approx(0.92)


@pytest.mark.asyncio
async def test_zero_threshold_disables_grouping(client: httpx.AsyncClient) -> None:
    """阈值为 0 表示关闭聚合，检索不受影响。"""
    await login_admin(client)
    response = await client.post("/api/search/settings", json={"threshold": 0})
    assert response.status_code == 200
    assert response.json()["event_threshold"] == pytest.approx(0.0)

    await configure_embedding(client)
    ids = seed_articles(client)
    embed_vectors(client, ids, {"数据库": unit(1, 0, 0)})

    events = await client.get("/api/search/events")
    assert events.status_code == 200
    assert events.json()["groups"] == []
    assert (await client.get("/api/search/status")).json()["enabled"] is True


@pytest.mark.asyncio
async def test_settings_can_toggle_grouping_off(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.post("/api/search/settings", json={"enabled": False})
    assert response.status_code == 200
    assert response.json()["event_grouping"] is False
