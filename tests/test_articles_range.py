"""文章列表时间范围过滤（since / until）接口测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.config import Config
from airss.main import create_app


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


@pytest.mark.asyncio
async def test_articles_since_and_until_filter_by_published_at(
    client: httpx.AsyncClient,
) -> None:
    await client.post(
        "/api/auth/register",
        json={"email": "user@example.com", "password": "a-long-enough-password"},
    )
    db = client._transport.app.state.db  # type: ignore[attr-defined]
    now = "2026-11-25T10:00:00.000000Z"
    user_id = int(db.write_conn.execute("SELECT id FROM users ORDER BY id").fetchone()["id"])
    feed_id = int(
        db.write_conn.execute(
            "INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)"
            " VALUES ('https://r.example/feed', 'https://r.example/feed', 'R', 'rss', 'public', ?) RETURNING id",
            (now,),
        ).fetchone()["id"]
    )
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, 3, ?)",
        (user_id, feed_id, now),
    )
    for uid, title, pub in [
        ("u1", "今天文章", "2026-11-25T08:00:00.000000Z"),
        ("u2", "昨天文章", "2026-11-24T08:00:00.000000Z"),
        ("u3", "前天文章", "2026-11-23T08:00:00.000000Z"),
    ]:
        db.write_conn.execute(
            "INSERT INTO articles (feed_id, unique_id, title, published_at, fetched_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (feed_id, uid, title, pub, now),
        )
    db.write_conn.commit()

    # 仅查询 11-24 当天窗口，即使 11-25 有更新的文章也不会挤掉它
    res = await client.get(
        "/api/articles",
        params={
            "filter": "all",
            "since": "2026-11-24T00:00:00Z",
            "until": "2026-11-25T00:00:00Z",
        },
    )
    assert res.status_code == 200
    titles = [item["title"] for item in res.json()["articles"]]
    assert titles == ["昨天文章"]

    bad = await client.get("/api/articles", params={"since": "not-a-date"})
    assert bad.status_code == 400
