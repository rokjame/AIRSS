"""以某篇为界批量标读的 HTTP 层测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.config import Config
from airss.main import create_app

STRONG = "a-long-enough-password"
NOW = "2026-01-01T00:00:00.000000Z"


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


def db_of(client: httpx.AsyncClient):
    return client._transport.app.state.db  # type: ignore[attr-defined]


async def register(client: httpx.AsyncClient, email: str) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def make_feed_with_articles(
    client: httpx.AsyncClient, *, url: str, count: int, title: str = "测试源"
) -> tuple[int, list[int]]:
    """造一个源和若干篇文章，发布时间从新到旧递减。"""
    db = db_of(client)
    conn = db.write_conn
    row = conn.execute(
        """
        INSERT INTO feeds (url, url_normalized, title, source_type, visibility, owner_id, listed, created_at)
        VALUES (?, ?, ?, 'rss', 'public', NULL, 1, ?) RETURNING id
        """,
        (url, url, title, NOW),
    ).fetchone()
    feed_id = int(row["id"])
    article_ids: list[int] = []
    for index in range(count):
        # index 0 最新
        published = f"2026-03-{20 - index:02d}T00:00:00.000000Z"
        created = conn.execute(
            """
            INSERT INTO articles (feed_id, unique_id, title, summary, published_at, fetched_at)
            VALUES (?, ?, ?, '', ?, ?) RETURNING id
            """,
            (feed_id, f"{url}#{index}", f"{title} 文章{index}", published, NOW),
        ).fetchone()
        article_ids.append(int(created["id"]))
    conn.commit()
    return feed_id, article_ids


async def subscribe(client: httpx.AsyncClient, feed_id: int) -> None:
    response = await client.post("/api/subscriptions", json={"feed_id": feed_id})
    assert response.status_code == 201, response.text


async def unread_total(client: httpx.AsyncClient) -> int:
    response = await client.get("/api/changes")
    assert response.status_code == 200, response.text
    return int(response.json()["unread_total"])


async def read_ids(client: httpx.AsyncClient, user_id: int) -> set[int]:
    db = db_of(client)
    rows = await db.fetch_all(
        "SELECT article_id FROM user_article_state WHERE user_id = ? AND is_read = 1",
        (user_id,),
    )
    return {int(row["article_id"]) for row in rows}


# ---------- 锚点批量标读 ----------


@pytest.mark.asyncio
async def test_bound_before_marks_older_half(client: httpx.AsyncClient) -> None:
    user_id = await register(client, "a@example.com")
    feed_id, ids = make_feed_with_articles(client, url="https://a.example/feed", count=5)
    await subscribe(client, feed_id)
    assert await unread_total(client) == 5

    anchor = ids[2]
    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "feed", "feed_id": feed_id, "bound_article_id": anchor, "bound_direction": "before"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["marked"] == 3
    assert await read_ids(client, user_id) == set(ids[2:])
    assert await unread_total(client) == 2


@pytest.mark.asyncio
async def test_bound_after_marks_newer_half(client: httpx.AsyncClient) -> None:
    user_id = await register(client, "a@example.com")
    feed_id, ids = make_feed_with_articles(client, url="https://a.example/feed", count=5)
    await subscribe(client, feed_id)

    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "feed", "feed_id": feed_id, "bound_article_id": ids[2], "bound_direction": "after"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["marked"] == 3
    assert await read_ids(client, user_id) == set(ids[:3])
    assert await unread_total(client) == 2


@pytest.mark.asyncio
async def test_bound_all_scope_only_touches_same_side(client: httpx.AsyncClient) -> None:
    """scope=all 时锚点两侧同样按时间划分，不因为范围大就全读。"""
    user_id = await register(client, "a@example.com")
    feed_a, ids_a = make_feed_with_articles(client, url="https://a.example/feed", count=3, title="A")
    feed_b, ids_b = make_feed_with_articles(client, url="https://b.example/feed", count=3, title="B")
    await subscribe(client, feed_a)
    await subscribe(client, feed_b)

    # 让两个源的发布时间交错，验证划分依据是时间而不是 feed
    db = db_of(client)
    for index, article_id in enumerate(ids_a):
        db.write_conn.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-03-{25 - index * 2:02d}T00:00:00.000000Z", article_id),
        )
    for index, article_id in enumerate(ids_b):
        db.write_conn.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-03-{24 - index * 2:02d}T00:00:00.000000Z", article_id),
        )
    db.write_conn.commit()

    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "all", "bound_article_id": ids_a[1], "bound_direction": "before"},
    )
    assert response.status_code == 200, response.text

    read = await read_ids(client, user_id)
    # ids_a[1] 在 2026-03-23，早于它的：ids_a[1]、ids_a[2]、ids_b[1]、ids_b[2]
    assert ids_a[1] in read and ids_a[2] in read
    assert ids_b[1] in read and ids_b[2] in read
    assert ids_a[0] not in read and ids_b[0] not in read


@pytest.mark.asyncio
async def test_bound_rejects_anchor_outside_scope(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_a, ids_a = make_feed_with_articles(client, url="https://a.example/feed", count=2, title="A")
    feed_b, ids_b = make_feed_with_articles(client, url="https://b.example/feed", count=2, title="B")
    await subscribe(client, feed_a)
    await subscribe(client, feed_b)

    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "feed", "feed_id": feed_a, "bound_article_id": ids_b[0]},
    )
    assert response.status_code == 400
    assert "范围" in response.json()["detail"]


@pytest.mark.asyncio
async def test_bound_rejects_unknown_direction(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id, ids = make_feed_with_articles(client, url="https://a.example/feed", count=2)
    await subscribe(client, feed_id)

    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "feed", "feed_id": feed_id, "bound_article_id": ids[0], "bound_direction": "sideways"},
    )
    assert response.status_code == 400
    assert "before" in response.json()["detail"]


@pytest.mark.asyncio
async def test_bound_rejects_other_users_article(client: httpx.AsyncClient) -> None:
    """锚点必须是自己能看到的文章，否则等于探测别人的文章是否存在。"""
    await register(client, "a@example.com")
    private_feed, ids = make_feed_with_articles(
        client, url="https://private.example/feed", count=2, title="私有"
    )
    # 把源改成别人的私有源（owner_id 必须指向真实用户，否则外键失败）
    db = db_of(client)
    owner = db.write_conn.execute(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES ('other@example.com', 'other@example.com', '', 'x', 'member', ?) RETURNING id",
        (NOW,),
    ).fetchone()
    db.write_conn.execute(
        "UPDATE feeds SET visibility = 'private', owner_id = ? WHERE id = ?",
        (int(owner["id"]), private_feed),
    )
    db.write_conn.commit()

    response = await client.post(
        "/api/articles/mark-all-read",
        json={"scope": "all", "bound_article_id": ids[0]},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_bound_without_anchor_still_marks_everything(client: httpx.AsyncClient) -> None:
    user_id = await register(client, "a@example.com")
    feed_id, ids = make_feed_with_articles(client, url="https://a.example/feed", count=4)
    await subscribe(client, feed_id)

    response = await client.post(
        "/api/articles/mark-all-read", json={"scope": "feed", "feed_id": feed_id}
    )
    assert response.status_code == 200, response.text
    assert response.json()["marked"] == 4
    assert await read_ids(client, user_id) == set(ids)
    assert await unread_total(client) == 0
