"""集成验收：跨模块走完整流程，只替换真实网络。

三条验收（tasks 16.1–16.3）都用 HTTP 接口驱动，不直接调 service 层——
验收的意义就是"用户按界面点下来，数据是自洽的"。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.config import Config
from airss.feed import preview as preview_mod
from airss.feed import refresh as refresh_mod
from airss.feed.fetch import FetchError, FetchResult
from airss.main import create_app
from tests.fixtures_feeds import RSS_2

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
        # 关掉后台巡检：验收只走手动刷新，避免后台抓取和断言抢时序
        await app.state.scheduler.stop()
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


def serving(body: str = RSS_2, *, status: int = 200, overrides: dict[str, str] | None = None):
    """替换抓取：默认返回同一份 RSS，可按 URL 覆盖，测试不碰网络。

    `unique_id` 全局唯一，两份源返回同一篇 guid 会被合并成同一篇文章；
    需要"两个源各有自己的文章"时用 `overrides` 给出不同的内容。
    """
    extra = overrides or {}

    async def _fetch(url: str, **kwargs: object) -> FetchResult:  # noqa: ANN003
        _ = kwargs
        return FetchResult(
            body=extra.get(url, body).encode(),
            content_type="application/rss+xml",
            final_url=url,
            status=status,
        )

    return _fetch


def failing(message: str = "站点服务器错误（HTTP 503），稍后重试"):
    async def _fetch(url: str, **kwargs: object) -> FetchResult:  # noqa: ANN003
        _ = (url, kwargs)
        raise FetchError(message)

    return _fetch


async def articles(client: httpx.AsyncClient, **params: object) -> list[dict[str, object]]:
    query = "&".join(f"{key}={value}" for key, value in params.items())
    response = await client.get(f"/api/articles?{query}" if query else "/api/articles")
    assert response.status_code == 200, response.text
    return list(response.json()["articles"])


async def unread_total(client: httpx.AsyncClient) -> int:
    response = await client.get("/api/changes")
    assert response.status_code == 200, response.text
    return int(response.json()["unread_total"])


async def add_feed(client: httpx.AsyncClient, url: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {"url": url}
    payload.update(extra)
    response = await client.post("/api/subscriptions", json=payload)
    assert response.status_code == 201, response.text
    return dict(response.json())


# ---------- 16.1 端到端 ----------


@pytest.mark.asyncio
async def test_admin_creates_feed_member_reads(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """管理员建公共源 → 成员订阅 → 抓取入库 → 阅读标记 → 计数正确。"""
    monkeypatch.setattr(preview_mod, "fetch", serving())
    monkeypatch.setattr(refresh_mod, "fetch", serving())

    await register(client, "admin@example.com")
    created = await add_feed(client, "https://example.com/feed", category="技术")
    feed_id = int(created["feed_id"])
    assert created["feed"]["visibility"] == "public"
    assert created["feed"]["owner_id"] is None
    # 预览阶段就拿到了真实标题，不用等第一次抓取
    assert created["feed"]["title"] == "Example Feed"

    # 成员能在公共目录里看到这条源，并订阅到自己的分类下
    await logout(client)
    await register(client, "member@example.com")
    catalog = await client.get("/api/feeds/catalog")
    assert catalog.status_code == 200
    assert [item["feed"]["id"] for item in catalog.json()] == [feed_id]

    subscribed = await client.post(
        "/api/subscriptions", json={"feed_id": feed_id, "category": "技术/Python"}
    )
    assert subscribed.status_code == 201, subscribed.text
    assert subscribed.json()["unread_count"] == 0

    refreshed = await client.post(f"/api/feeds/{feed_id}/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["ok"] is True
    assert refreshed.json()["inserted"] == 2
    assert await unread_total(client) == 2

    listed = await articles(client, filter="unread")
    assert {item["title"] for item in listed} == {"第一篇", "第二篇"}
    assert all(item["feed_title"] == "Example Feed" for item in listed)

    # 详情页只带已缓存正文，不因缺正文而失败
    first = int(listed[0]["id"])
    detail = await client.get(f"/api/articles/{first}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["title"] == listed[0]["title"]

    marked = await client.patch(f"/api/articles/{first}/state", json={"is_read": True})
    assert marked.status_code == 200, marked.text
    assert marked.json()["is_read"] is True
    assert marked.json()["unread_delta"] == -1
    assert await unread_total(client) == 1

    all_read = await client.post("/api/articles/mark-all-read", json={"scope": "all"})
    assert all_read.status_code == 200, all_read.text
    assert all_read.json()["marked"] == 1
    assert await unread_total(client) == 0

    # 同一公共源下，管理员的未读不受成员已读影响
    await logout(client)
    await login(client, "admin@example.com")
    assert await unread_total(client) == 2


# ---------- 16.2 权限隔离 ----------


@pytest.mark.asyncio
async def test_two_members_are_fully_isolated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个成员之间：订阅、分类、已读状态、知识库互不可见。"""
    private_rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Alice 私有源</title>
  <link>https://alice.example</link>
  <item>
    <title>私有一</title>
    <link>https://alice.example/1</link>
    <guid isPermaLink="false">alice-1</guid>
    <pubDate>Mon, 02 Jan 2026 10:00:00 GMT</pubDate>
  </item>
  <item>
    <title>私有二</title>
    <link>https://alice.example/2</link>
    <guid isPermaLink="false">alice-2</guid>
    <pubDate>Mon, 02 Jan 2026 11:00:00 GMT</pubDate>
  </item>
</channel></rss>
"""
    monkeypatch.setattr(
        preview_mod,
        "fetch",
        serving(overrides={"https://alice.example/feed": private_rss}),
    )
    monkeypatch.setattr(
        refresh_mod, "fetch", serving(overrides={"https://alice.example/feed": private_rss})
    )

    await register(client, "admin@example.com")
    shared = await add_feed(client, "https://example.com/feed")
    feed_id = int(shared["feed_id"])
    await client.post(f"/api/feeds/{feed_id}/refresh")

    await logout(client)
    alice = await register(client, "alice@example.com")
    await client.post("/api/subscriptions", json={"feed_id": feed_id, "category": "Alice"})
    alice_articles = await articles(client)
    assert len(alice_articles) == 2
    alice_read = int(alice_articles[0]["id"])
    await client.patch(
        f"/api/articles/{alice_read}/state", json={"is_read": True, "is_favorite": True}
    )

    # Alice 自己建一个私有源，里面也塞两篇
    private = await add_feed(client, "https://alice.example/feed")
    private_id = int(private["feed_id"])
    assert private["feed"]["visibility"] == "private"
    assert private["feed"]["owner_id"] == alice
    await client.post(f"/api/feeds/{private_id}/refresh")
    private_articles = await articles(client, scope="feed", feed_id=private_id)
    assert len(private_articles) == 2
    private_article = int(private_articles[0]["id"])

    await logout(client)
    bob = await register(client, "bob@example.com")
    await client.post("/api/subscriptions", json={"feed_id": feed_id, "category": "Bob"})

    # 订阅与分类各归各的
    bob_subs = (await client.get("/api/subscriptions")).json()
    assert [item["category"] for item in bob_subs["subscriptions"]] == ["Bob"]
    assert bob_subs["categories"] == ["Bob"]
    assert bob != alice

    # 已读与收藏不串：Bob 眼里仍是两篇未读、零收藏
    assert await unread_total(client) == 2
    assert len(await articles(client, filter="unread")) == 2
    assert await articles(client, filter="favorite") == []
    assert (await client.get(f"/api/articles/{alice_read}")).json()["is_read"] is False

    # 私有源对别人按不存在处理：目录、详情、文章、状态写入全部拒绝
    catalog_ids = [item["feed"]["id"] for item in (await client.get("/api/feeds/catalog")).json()]
    assert private_id not in catalog_ids
    assert (await client.get(f"/api/feeds/{private_id}")).status_code == 404
    assert (await client.get(f"/api/articles/{private_article}")).status_code == 404
    assert (
        await client.patch(f"/api/articles/{private_article}/state", json={"is_read": True})
    ).status_code == 404
    assert await articles(client, scope="feed", feed_id=private_id) == []

    # 导出也只含自己的订阅
    opml = await client.get("/api/opml/export")
    assert opml.status_code == 200
    assert "alice.example" not in opml.text

    # 知识库：Alice 加入的文章，Bob 看不到也取不到片段
    await logout(client)
    await login(client, "alice@example.com")
    added = await client.post(
        "/api/kb/documents/from-article", json={"article_id": int(alice_articles[1]["id"])}
    )
    assert added.status_code == 201, added.text
    document_id = int(added.json()["id"])

    await logout(client)
    await login(client, "bob@example.com")
    bob_docs = (await client.get("/api/kb/documents")).json()
    assert bob_docs["documents"] == []
    assert bob_docs["total"] == 0
    assert (await client.get(f"/api/kb/documents/{document_id}/chunks")).status_code == 404
    assert (await client.delete(f"/api/kb/documents/{document_id}")).status_code == 404

    await logout(client)
    await login(client, "alice@example.com")
    chunks = await client.get(f"/api/kb/documents/{document_id}/chunks")
    assert chunks.status_code == 200, chunks.text


# ---------- 16.3 故障验收 ----------


@pytest.mark.asyncio
async def test_fetch_failure_enters_backoff(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抓取失败不抛 5xx，落 last_error 与失败计数，并把下次刷新推后。"""
    monkeypatch.setattr(preview_mod, "fetch", serving())
    monkeypatch.setattr(refresh_mod, "fetch", failing())

    before = datetime.now(timezone.utc)
    await register(client, "a@example.com")
    created = await add_feed(client, "https://example.com/feed")
    feed_id = int(created["feed_id"])

    for _ in range(3):
        response = await client.post(f"/api/feeds/{feed_id}/refresh")
        assert response.status_code == 200, response.text
        assert response.json()["ok"] is False
        assert "服务器错误" in response.json()["error"]

    feed = (await client.get(f"/api/feeds/{feed_id}")).json()
    assert feed["failure_count"] == 3
    assert "服务器错误" in feed["last_error"]
    assert feed["last_success_at"] is None

    from airss.store.clock import from_iso

    row = db_of(client).write_conn.execute(
        "SELECT next_refresh_at FROM feeds WHERE id = ?", (feed_id,)
    ).fetchone()
    next_at = from_iso(str(row["next_refresh_at"]))
    # 第 3 次失败起 30 分钟退避，后面每次翻倍
    assert next_at - before >= timedelta(minutes=29)


@pytest.mark.asyncio
async def test_ai_unavailable_does_not_block_reading(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没配 AI 时摘要接口给出可读提示，阅读路径完全不受影响。"""
    monkeypatch.setattr(preview_mod, "fetch", serving())
    monkeypatch.setattr(refresh_mod, "fetch", serving())

    await register(client, "a@example.com")
    created = await add_feed(client, "https://example.com/feed")
    feed_id = int(created["feed_id"])
    await client.post(f"/api/feeds/{feed_id}/refresh")

    status = (await client.get("/api/ai/status")).json()
    assert status["enabled"] is False

    article_id = int((await articles(client))[0]["id"])
    summary = await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert summary.status_code == 200, summary.text
    assert summary.json()["enabled"] is False
    assert summary.json()["reason"]

    # 阅读链路照常
    assert (await client.get(f"/api/articles/{article_id}")).status_code == 200
    assert len(await articles(client, filter="unread")) == 2
    assert (
        await client.patch(f"/api/articles/{article_id}/state", json={"is_read": True})
    ).status_code == 200


@pytest.mark.asyncio
async def test_ssrf_target_is_rejected(client: httpx.AsyncClient) -> None:
    """加源时指向内网地址：拒绝且不落库。"""
    await register(client, "a@example.com")

    response = await client.post(
        "/api/subscriptions", json={"url": "http://127.0.0.1:8080/feed"}
    )
    assert response.status_code == 400, response.text
    assert "内网或保留地址" in response.json()["detail"]

    assert (await client.get("/api/subscriptions")).json()["subscriptions"] == []
    assert (await client.get("/api/feeds/catalog")).json() == []
    row = db_of(client).write_conn.execute("SELECT COUNT(*) AS n FROM feeds").fetchone()
    assert int(row["n"]) == 0


@pytest.mark.asyncio
async def test_article_full_content_endpoints(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_content import PAGE

    monkeypatch.setattr(preview_mod, "fetch", serving())
    monkeypatch.setattr(refresh_mod, "fetch", serving())

    async def mock_fetch(url, **kwargs):
        from airss.feed.fetch import FetchResult

        return FetchResult(
            body=PAGE.encode("utf-8"),
            content_type="text/html",
            final_url=url,
            status=200,
        )

    monkeypatch.setattr("airss.feed.content.fetch", mock_fetch)

    await register(client, "reader@example.com")
    created = await add_feed(client, "https://example.com/feed")
    feed_id = int(created["feed_id"])
    await client.post(f"/api/feeds/{feed_id}/refresh")

    article_list = await articles(client)
    assert len(article_list) >= 1
    article_id = int(article_list[0]["id"])

    # 1. 常规获取正文
    content_res = await client.get(f"/api/articles/{article_id}/content")
    assert content_res.status_code == 200
    assert content_res.json()["available"] is True

    # 2. 强制提取原网页全文 API
    fetch_res = await client.post(f"/api/articles/{article_id}/fetch-content")
    assert fetch_res.status_code == 200
    data = fetch_res.json()
    assert data["available"] is True
    assert data["source"] == "fetch"
    assert "正文内容" in (data["text"] or "")

    # 3. GET 带 ?force=true
    force_res = await client.get(f"/api/articles/{article_id}/content?force=true")
    assert force_res.status_code == 200
    assert force_res.json()["source"] == "fetch"


@pytest.mark.asyncio
async def test_content_local_only_never_fetches_the_web(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """local_only 只读库内正文：预取靠它才敢在后台批量取，不能替用户抓外站。"""
    from tests.test_content import PAGE

    calls: list[str] = []

    async def counting_fetch(url: str, **kwargs: object) -> FetchResult:
        calls.append(url)
        return FetchResult(
            body=PAGE.encode("utf-8"),
            content_type="text/html",
            final_url=url,
            status=200,
        )

    monkeypatch.setattr(preview_mod, "fetch", serving())
    monkeypatch.setattr(refresh_mod, "fetch", serving())
    monkeypatch.setattr("airss.feed.content.fetch", counting_fetch)

    await register(client, "prefetch@example.com")
    created = await add_feed(client, "https://example.com/feed")
    await client.post(f"/api/feeds/{int(created['feed_id'])}/refresh")
    article_id = int((await articles(client))[0]["id"])

    # 库里还没有这篇的正文行，local_only 必须直接返回空，且不落失败记录
    rows_before = db_of(client).write_conn.execute(
        "SELECT COUNT(*) AS n FROM article_contents WHERE article_id = ?", (article_id,)
    ).fetchone()["n"]

    res = await client.get(f"/api/articles/{article_id}/content?local_only=true")
    assert res.status_code == 200
    assert res.json()["available"] is False
    assert calls == [], f"local_only 不该发请求，却抓了 {calls}"

    rows_after = db_of(client).write_conn.execute(
        "SELECT COUNT(*) AS n FROM article_contents WHERE article_id = ?", (article_id,)
    ).fetchone()["n"]
    assert rows_after == rows_before, "local_only 未抓取，不该写入失败记录"

    # 库里已有正文时，local_only 直接读出来，同样不该再发请求
    calls.clear()
    filled = await client.get(f"/api/articles/{article_id}/content?force=true")
    assert filled.status_code == 200
    assert len(calls) == 1, "force=true 应当抓一次并落库"

    calls.clear()
    cached = await client.get(f"/api/articles/{article_id}/content?local_only=true")
    assert cached.status_code == 200
    assert cached.json()["available"] is True
    assert calls == [], "库内已有正文时 local_only 不该发请求"
