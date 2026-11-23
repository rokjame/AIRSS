"""订阅、公共目录、OPML 与变更轮询的 HTTP 层测试。"""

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


async def logout(client: httpx.AsyncClient) -> None:
    await client.post("/api/auth/logout")


async def login(client: httpx.AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/auth/login", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 200, response.text


def make_feed(
    client: httpx.AsyncClient,
    *,
    url: str,
    title: str = "测试源",
    visibility: str = "public",
    owner_id: int | None = None,
    listed: int = 1,
    articles: int = 0,
) -> int:
    db = db_of(client)
    row = db.write_conn.execute(
        """
        INSERT INTO feeds (url, url_normalized, title, source_type, visibility, owner_id, listed, created_at)
        VALUES (?, ?, ?, 'rss', ?, ?, ?, ?) RETURNING id
        """,
        (url, url, title, visibility, owner_id, listed, NOW),
    ).fetchone()
    feed_id = int(row["id"])
    for index in range(articles):
        db.write_conn.execute(
            """
            INSERT INTO articles (feed_id, unique_id, title, summary, published_at, fetched_at)
            VALUES (?, ?, ?, '', ?, ?)
            """,
            (feed_id, f"{url}#{index}", f"{title} 文章{index}", NOW, NOW),
        )
    db.write_conn.commit()
    return feed_id


def set_change_seq(client: httpx.AsyncClient, user_id: int, value: int = 0) -> None:
    db = db_of(client)
    db.write_conn.execute("UPDATE users SET change_seq = ? WHERE id = ?", (value, user_id))
    db.write_conn.commit()


# ---------- 订阅列表与分类 ----------


@pytest.mark.asyncio
async def test_new_user_has_empty_subscription_list(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.get("/api/subscriptions")
    assert response.status_code == 200
    body = response.json()
    assert body["subscriptions"] == []
    assert body["categories"] == []


@pytest.mark.asyncio
async def test_subscribe_existing_feed_by_id(client: httpx.AsyncClient) -> None:
    user_id = await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", title="技术源", articles=3)

    response = await client.post(
        "/api/subscriptions", json={"feed_id": feed_id, "category": "技术/Python"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["feed_id"] == feed_id
    assert body["category"] == "技术/Python"
    # 初始未读 = 源已有文章数
    assert body["unread_count"] == 3
    assert body["feed"]["title"] == "技术源"
    _ = user_id


@pytest.mark.asyncio
async def test_subscribe_is_idempotent_and_keeps_category(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")

    first = await client.post(
        "/api/subscriptions", json={"feed_id": feed_id, "category": "技术"}
    )
    assert first.status_code == 201

    second = await client.post(
        "/api/subscriptions", json={"feed_id": feed_id, "category": "别的"}
    )
    assert second.status_code == 201
    assert second.json()["category"] == "技术"

    listed = (await client.get("/api/subscriptions")).json()
    assert len(listed["subscriptions"]) == 1


@pytest.mark.asyncio
async def test_two_users_keep_separate_categories(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")

    await client.post("/api/subscriptions", json={"feed_id": feed_id, "category": "技术"})
    await logout(client)
    await register(client, "member@example.com")
    await client.post("/api/subscriptions", json={"feed_id": feed_id, "category": "稍后看"})

    mine = (await client.get("/api/subscriptions")).json()
    assert [s["category"] for s in mine["subscriptions"]] == ["稍后看"]

    await logout(client)
    await login(client, "admin@example.com")
    admin = (await client.get("/api/subscriptions")).json()
    assert [s["category"] for s in admin["subscriptions"]] == ["技术"]


@pytest.mark.asyncio
async def test_category_tree_groups_by_path(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    plain = make_feed(client, url="https://a.example/feed")
    nested = make_feed(client, url="https://b.example/feed")
    loose = make_feed(client, url="https://c.example/feed")

    await client.post("/api/subscriptions", json={"feed_id": plain, "category": "技术"})
    await client.post(
        "/api/subscriptions", json={"feed_id": nested, "category": "技术/Python"}
    )
    await client.post("/api/subscriptions", json={"feed_id": loose})

    body = (await client.get("/api/subscriptions/tree")).json()
    assert set(body["categories"]) == {"技术", "技术/Python"}
    assert [s["feed_id"] for s in body["categories"]["技术"]] == [plain]
    assert [s["feed_id"] for s in body["uncategorized"]] == [loose]


@pytest.mark.asyncio
async def test_path_prefix_does_not_confuse_similar_categories(
    client: httpx.AsyncClient,
) -> None:
    """'技术' 不该匹配到 '技术评论'——分类前缀按分隔符比对。"""
    await register(client, "a@example.com")
    tech = make_feed(client, url="https://a.example/feed", title="技术源")
    review = make_feed(client, url="https://b.example/feed", title="评论源")

    await client.post("/api/subscriptions", json={"feed_id": tech, "category": "技术"})
    await client.post(
        "/api/subscriptions", json={"feed_id": review, "category": "技术评论"}
    )

    body = (await client.get("/api/subscriptions/tree")).json()
    assert [s["feed_id"] for s in body["categories"]["技术"]] == [tech]
    assert [s["feed_id"] for s in body["categories"]["技术评论"]] == [review]


@pytest.mark.asyncio
async def test_update_subscription_fields(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.patch(
        f"/api/subscriptions/{feed_id}",
        json={"category": " 技术 / Python ", "position": 5, "custom_title": "改名了"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["category"] == "技术/Python"
    assert body["position"] == 5
    assert body["custom_title"] == "改名了"


@pytest.mark.asyncio
async def test_update_missing_subscription_returns_404(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    response = await client.patch(f"/api/subscriptions/{feed_id}", json={"category": "技术"})
    assert response.status_code == 404
    assert response.json()["detail"] == "订阅不存在"


@pytest.mark.asyncio
async def test_view_mode_round_trips_through_http(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    listed = (await client.get("/api/subscriptions")).json()["subscriptions"]
    assert listed[0]["view_mode"] == ""

    response = await client.patch(
        f"/api/subscriptions/{feed_id}", json={"view_mode": "webpage"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["view_mode"] == "webpage"

    # 空串恢复跟随全局
    response = await client.patch(f"/api/subscriptions/{feed_id}", json={"view_mode": ""})
    assert response.status_code == 200, response.text
    assert response.json()["view_mode"] == ""


@pytest.mark.asyncio
async def test_unknown_view_mode_is_rejected(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.patch(
        f"/api/subscriptions/{feed_id}", json={"view_mode": "iframe"}
    )
    assert response.status_code == 400
    assert "打开方式" in response.json()["detail"]


@pytest.mark.asyncio
async def test_too_long_category_is_rejected(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.patch(
        f"/api/subscriptions/{feed_id}", json={"category": "长" * 300}
    )
    assert response.status_code == 400
    assert "分类名过长" in response.json()["detail"]


@pytest.mark.asyncio
async def test_unsubscribe_only_removes_relation(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", articles=2)
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    await logout(client)
    await register(client, "member@example.com")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.delete(f"/api/subscriptions/{feed_id}")
    assert response.status_code == 204

    # 另一个人的订阅与源本身都还在
    db = db_of(client)
    row = db.write_conn.execute(
        "SELECT COUNT(*) AS n FROM subscriptions WHERE feed_id = ?", (feed_id,)
    ).fetchone()
    assert int(row["n"]) == 1
    assert db.write_conn.execute(
        "SELECT COUNT(*) AS n FROM articles WHERE feed_id = ?", (feed_id,)
    ).fetchone()["n"] == 2

    again = await client.delete(f"/api/subscriptions/{feed_id}")
    assert again.status_code == 404


# ---------- 公共目录与可见性 ----------


@pytest.mark.asyncio
async def test_catalog_lists_only_listed_public_feeds(client: httpx.AsyncClient) -> None:
    admin_id = await register(client, "admin@example.com")
    visible = make_feed(client, url="https://a.example/feed", title="公开源")
    make_feed(client, url="https://b.example/feed", title="下架源", listed=0)
    make_feed(
        client,
        url="https://c.example/feed",
        title="私有源",
        visibility="private",
        owner_id=admin_id,
    )

    body = (await client.get("/api/feeds/catalog")).json()
    assert [item["feed"]["id"] for item in body] == [visible]
    assert body[0]["subscribed"] is False


@pytest.mark.asyncio
async def test_catalog_marks_subscribed(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    body = (await client.get("/api/feeds/catalog")).json()
    assert body[0]["subscribed"] is True


@pytest.mark.asyncio
async def test_catalog_search_filters_by_keyword(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    make_feed(client, url="https://a.example/feed", title="前端周刊")
    make_feed(client, url="https://b.example/feed", title="数据库月报")

    body = (await client.get("/api/feeds/catalog", params={"q": "前端"})).json()
    assert len(body) == 1
    assert body[0]["feed"]["title"] == "前端周刊"


@pytest.mark.asyncio
async def test_private_feed_is_invisible_to_others(client: httpx.AsyncClient) -> None:
    owner_id = await register(client, "admin@example.com")
    private_id = make_feed(
        client,
        url="https://p.example/feed",
        visibility="private",
        owner_id=owner_id,
        title="私有",
    )
    await logout(client)
    await register(client, "member@example.com")

    detail = await client.get(f"/api/feeds/{private_id}")
    assert detail.status_code == 404

    subscribe = await client.post("/api/subscriptions", json={"feed_id": private_id})
    assert subscribe.status_code == 404


@pytest.mark.asyncio
async def test_member_cannot_delist_public_feed(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await logout(client)
    await register(client, "member@example.com")

    response = await client.patch(f"/api/feeds/{feed_id}", json={"listed": False})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_delist_keeps_existing_subscription(client: httpx.AsyncClient) -> None:
    admin_id = await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", articles=1)
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.patch(f"/api/feeds/{feed_id}", json={"listed": False})
    assert response.status_code == 200
    assert response.json()["listed"] is False

    # 目录里没了，但订阅列表还在，文章也还能读
    catalog = (await client.get("/api/feeds/catalog")).json()
    assert catalog == []
    subs = (await client.get("/api/subscriptions")).json()
    assert [s["feed_id"] for s in subs["subscriptions"]] == [feed_id]
    _ = admin_id

    relist = await client.patch(f"/api/feeds/{feed_id}", json={"listed": True})
    assert relist.status_code == 200
    assert len((await client.get("/api/feeds/catalog")).json()) == 1


@pytest.mark.asyncio
async def test_member_cannot_subscribe_to_delisted_feed(client: httpx.AsyncClient) -> None:
    """下架后只保留存量订阅，新用户不该还能凭 id 加进来（spec public-catalog）。"""
    await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", listed=0)
    await logout(client)
    await register(client, "member@example.com")

    response = await client.post("/api/subscriptions", json={"feed_id": feed_id})
    assert response.status_code == 404

    subs = (await client.get("/api/subscriptions")).json()
    assert subs["subscriptions"] == []


@pytest.mark.asyncio
async def test_member_cannot_subscribe_to_delisted_feed_by_url(
    client: httpx.AsyncClient,
) -> None:
    """按 URL 添加会复用已有源，这条路也得拦住，否则下架形同虚设。"""
    await register(client, "admin@example.com")
    make_feed(client, url="https://a.example/feed", listed=0)
    await logout(client)
    await register(client, "member@example.com")

    response = await client.post(
        "/api/subscriptions", json={"url": "https://a.example/feed"}
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_delisted_feed_still_accepts_existing_subscriber(
    client: httpx.AsyncClient,
) -> None:
    """已订阅者重复提交是幂等的，不该因为源下架而报错。"""
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", articles=1)
    await client.post("/api/subscriptions", json={"feed_id": feed_id})
    await client.patch(f"/api/feeds/{feed_id}", json={"listed": False})

    again = await client.post("/api/subscriptions", json={"feed_id": feed_id})
    assert again.status_code == 201

    subs = (await client.get("/api/subscriptions")).json()
    assert [item["feed_id"] for item in subs["subscriptions"]] == [feed_id]


@pytest.mark.asyncio
async def test_promote_private_feed_to_public(client: httpx.AsyncClient) -> None:
    admin_id = await register(client, "admin@example.com")
    feed_id = make_feed(
        client,
        url="https://p.example/feed",
        visibility="private",
        owner_id=admin_id,
        articles=2,
    )
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.patch(f"/api/feeds/{feed_id}", json={"public": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["visibility"] == "public"
    assert body["owner_id"] is None
    assert body["listed"] is True

    # 文章与原订阅都保留
    db = db_of(client)
    assert db.write_conn.execute(
        "SELECT COUNT(*) AS n FROM articles WHERE feed_id = ?", (feed_id,)
    ).fetchone()["n"] == 2
    assert db.write_conn.execute(
        "SELECT COUNT(*) AS n FROM subscriptions WHERE feed_id = ?", (feed_id,)
    ).fetchone()["n"] == 1


@pytest.mark.asyncio
async def test_owner_can_delete_private_feed(client: httpx.AsyncClient) -> None:
    owner_id = await register(client, "admin@example.com")
    feed_id = make_feed(
        client,
        url="https://p.example/feed",
        visibility="private",
        owner_id=owner_id,
        articles=2,
    )
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.delete(f"/api/feeds/{feed_id}")
    assert response.status_code == 204

    db = db_of(client)
    assert db.write_conn.execute("SELECT COUNT(*) AS n FROM feeds").fetchone()["n"] == 0
    # 文章与订阅随外键级联清理
    assert db.write_conn.execute("SELECT COUNT(*) AS n FROM articles").fetchone()["n"] == 0
    assert (
        db.write_conn.execute("SELECT COUNT(*) AS n FROM subscriptions").fetchone()["n"] == 0
    )


@pytest.mark.asyncio
async def test_member_cannot_delete_public_feed(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await logout(client)
    await register(client, "member@example.com")

    response = await client.delete(f"/api/feeds/{feed_id}")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_add_by_url_rejects_empty(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post("/api/subscriptions", json={"url": "   "})
    assert response.status_code == 400
    assert response.json()["detail"] == "请填写订阅地址"


@pytest.mark.asyncio
async def test_add_by_url_rejects_bad_url(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post("/api/subscriptions", json={"url": "http://"})
    assert response.status_code == 400
    assert "地址格式不正确" in response.json()["detail"]


# ---------- 变更轮询 ----------


@pytest.mark.asyncio
async def test_changes_reports_zero_for_fresh_user(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    body = (await client.get("/api/changes")).json()
    assert body["article_seq"] == 0
    assert body["user_seq"] == 0
    assert body["unread_total"] == 0


@pytest.mark.asyncio
async def test_changes_include_unread_total(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", articles=4)
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    body = (await client.get("/api/changes")).json()
    assert body["unread_total"] == 4


@pytest.mark.asyncio
async def test_reading_another_users_feed_does_not_move_my_seq(
    client: httpx.AsyncClient,
) -> None:
    """别人的私有源入库只推进他自己的 user_seq。"""
    owner_id = await register(client, "admin@example.com")
    await logout(client)
    me = await register(client, "member@example.com")

    before = (await client.get("/api/changes")).json()["user_seq"]

    # 管理员在自己的私有源里入库文章（直接调 service 层，模拟调度器）
    from airss.feed.model import RawEntry
    from airss.feed.store import save_entries
    from airss.store.clock import SystemClock

    db = db_of(client)
    feed_id = make_feed(
        client, url="https://p.example/feed", visibility="private", owner_id=owner_id
    )
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, 0, ?)",
        (owner_id, feed_id, NOW),
    )
    db.write_conn.commit()

    from datetime import datetime, timezone

    feed = await _feed(db, feed_id)
    await save_entries(
        db,
        feed,
        [RawEntry(title="新文章", guid="g1", url="https://p.example/1")],
        now=datetime.now(timezone.utc),
    )
    _ = SystemClock

    after = (await client.get("/api/changes")).json()["user_seq"]
    assert after == before
    _ = me


async def _feed(db, feed_id: int):
    from airss.feed.store import get_feed

    feed = await get_feed(db, feed_id)
    assert feed is not None
    return feed


@pytest.mark.asyncio
async def test_recompute_fixes_drifted_counts(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", articles=2)
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    db = db_of(client)
    db.write_conn.execute(
        "UPDATE subscriptions SET unread_count = 99 WHERE feed_id = ?", (feed_id,)
    )
    db.write_conn.commit()

    response = await client.post("/api/counts/recompute")
    assert response.status_code == 200
    assert response.json()["fixed"] == 1

    row = db.write_conn.execute(
        "SELECT unread_count FROM subscriptions WHERE feed_id = ?", (feed_id,)
    ).fetchone()
    assert int(row["unread_count"]) == 2


# ---------- OPML ----------


OPML_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>订阅</title></head>
  <body>
    <outline text="技术">
      <outline text="A" type="rss" xmlUrl="https://a.example/feed" htmlUrl="https://a.example"/>
    </outline>
    <outline text="B" type="rss" xmlUrl="https://b.example/feed"/>
  </body>
</opml>
""".encode()


@pytest.mark.asyncio
async def test_opml_export_contains_categories(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed", title="技术源")
    await client.post("/api/subscriptions", json={"feed_id": feed_id, "category": "技术"})

    response = await client.get("/api/opml/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "airss-subscriptions.opml" in response.headers["content-disposition"]
    assert "技术" in response.text
    assert "https://a.example/feed" in response.text


@pytest.mark.asyncio
async def test_opml_import_reports_failures_without_rolling_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一个坏地址不该让整批导入失败。"""
    await register(client, "a@example.com")
    ok_id = make_feed(client, url="https://a.example/feed", title="已有源")

    calls: list[str] = []

    async def fake_preview(url, **kwargs):  # noqa: ANN001, ANN003, ANN202
        calls.append(url)
        from airss.feed.preview import PreviewError

        # 已存在的源不该走到预览；真走到了也让它成功，好判断是谁的问题
        if url == "https://a.example/feed":
            raise AssertionError("已存在的源不该触发预览")
        raise PreviewError("这个地址不像订阅源：HTTP 404")

    from airss.opml import import_ as opml_import

    monkeypatch.setattr(opml_import, "preview", fake_preview)

    response = await client.post(
        "/api/opml/import",
        files={"file": ("subs.opml", OPML_SAMPLE, "text/x-opml")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # a.example 已存在 → 直接订阅；b.example 需要预览 → 被桩打断记为失败
    assert body["imported"] == 1
    assert len(body["failed"]) == 1
    assert body["failed"][0]["url"] == "https://b.example/feed"
    assert calls == ["https://b.example/feed"]

    subs = (await client.get("/api/subscriptions")).json()
    assert [s["feed_id"] for s in subs["subscriptions"]] == [ok_id]


@pytest.mark.asyncio
async def test_opml_import_rejects_empty_file(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post(
        "/api/opml/import", files={"file": ("empty.opml", b"", "text/x-opml")}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "文件是空的"


@pytest.mark.asyncio
async def test_opml_import_rejects_garbage(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post(
        "/api/opml/import", files={"file": ("bad.opml", b"not xml at all", "text/plain")}
    )
    assert response.status_code == 400


# ---------- 访问控制 ----------


@pytest.mark.asyncio
async def test_endpoints_require_login(client: httpx.AsyncClient) -> None:
    for path in ["/api/subscriptions", "/api/feeds/catalog", "/api/changes"]:
        response = await client.get(path)
        assert response.status_code == 401, path

# ---------- 拖拽排序：一次提交整份布局 ----------


@pytest.mark.asyncio
async def test_layout_assigns_positions_by_order(client: httpx.AsyncClient) -> None:
    """提交的顺序就是新顺序，position 由服务端按数组下标生成。"""
    await register(client, "a@example.com")
    first = make_feed(client, url="https://a.example/1")
    second = make_feed(client, url="https://a.example/2")
    third = make_feed(client, url="https://a.example/3")
    for feed_id in (first, second, third):
        await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.post(
        "/api/subscriptions/layout",
        json={
            "items": [
                {"feed_id": third, "category": "读书"},
                {"feed_id": first, "category": "读书"},
                {"feed_id": second, "category": "读书"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 3

    subs = (await client.get("/api/subscriptions")).json()["subscriptions"]
    assert [(item["feed_id"], item["position"]) for item in subs] == [
        (third, 0),
        (first, 1),
        (second, 2),
    ]


@pytest.mark.asyncio
async def test_layout_moves_feed_to_another_category(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    keep = make_feed(client, url="https://a.example/keep")
    move = make_feed(client, url="https://a.example/move")
    await client.post("/api/subscriptions", json={"feed_id": keep, "category": "技术"})
    await client.post("/api/subscriptions", json={"feed_id": move, "category": "技术"})

    response = await client.post(
        "/api/subscriptions/layout",
        json={
            "items": [
                {"feed_id": keep, "category": "技术"},
                {"feed_id": move, "category": "技术/AI"},
            ]
        },
    )
    assert response.status_code == 200, response.text

    rows = {
        item["feed_id"]: item["category"]
        for item in (await client.get("/api/subscriptions")).json()["subscriptions"]
    }
    assert rows == {keep: "技术", move: "技术/AI"}


@pytest.mark.asyncio
async def test_layout_rejects_feed_of_another_user(client: httpx.AsyncClient) -> None:
    owner_id = await register(client, "b@example.com")
    theirs = make_feed(
        client, url="https://b.example/theirs", visibility="private", owner_id=owner_id
    )
    await client.post("/api/subscriptions", json={"feed_id": theirs})
    await logout(client)

    await register(client, "a@example.com")
    response = await client.post(
        "/api/subscriptions/layout",
        json={"items": [{"feed_id": theirs, "category": "读书"}]},
    )
    assert response.status_code == 400
    assert "未订阅" in response.json()["detail"]


@pytest.mark.asyncio
async def test_layout_rejects_category_beyond_five_levels(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    feed_id = make_feed(client, url="https://a.example/feed")
    await client.post("/api/subscriptions", json={"feed_id": feed_id})

    response = await client.post(
        "/api/subscriptions/layout",
        json={"items": [{"feed_id": feed_id, "category": "一/二/三/四/五/六"}]},
    )
    assert response.status_code == 400
    assert "5 级" in response.json()["detail"]


@pytest.mark.asyncio
async def test_layout_accepts_empty_items(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post("/api/subscriptions/layout", json={"items": []})
    assert response.status_code == 200
    assert response.json()["updated"] == 0
