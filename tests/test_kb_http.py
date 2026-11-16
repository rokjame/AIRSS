"""知识库 HTTP 层测试：上传、检索、问答、隔离与容量。"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.ai.config import ModelSettings
from airss.api import kb_routes
from airss.config import Config
from airss.main import create_app

STRONG = "a-long-enough-password"
MODEL = "text-embedding-3-small"
DIM = 8


def vector_for(text: str) -> list[float]:
    """确定性向量：同关键词同方向。"""
    table = {"并发": [1.0, 0.0], "厨艺": [0.0, 1.0], "前端": [0.0, 0.0, 1.0]}
    for key, head in table.items():
        if key in text:
            vector = head + [0.0] * (DIM - len(head))
            norm = sum(v * v for v in vector) ** 0.5 or 1.0
            return [v / norm for v in vector]
    digest = hashlib.sha256(text.encode()).digest()
    raw = [((b / 255.0) - 0.5) for b in digest[:DIM]]
    norm = sum(v * v for v in raw) ** 0.5 or 1.0
    return [v / norm for v in raw]


class FakeProvider:
    name = "fake"
    model = MODEL

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.answer = "根据资料，并发写入需要 WAL [1]"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.queries.extend(texts)
        return [vector_for(text) for text in texts]

    async def complete(self, messages, *, max_tokens=None, temperature=0.3):  # noqa: ANN001, ANN201
        from airss.ai.types import Completion, Usage

        return Completion(text=self.answer, model=MODEL, usage=Usage())

    def stream(self, messages, *, max_tokens=None, temperature=0.3):  # noqa: ANN001, ANN201
        raise NotImplementedError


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


async def configure_ai(client: httpx.AsyncClient) -> None:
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


def patch_setup(monkeypatch: pytest.MonkeyPatch, provider: object) -> None:
    """把路由里的向量服务换成假 provider，避免真的发请求。"""

    async def fake_setup(db, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config

        return (
            ai_config.AiConfig(models=ModelSettings(embedding=MODEL, default="gpt-4o-mini")),
            provider,
        )

    monkeypatch.setattr(kb_routes, "embedding_setup", fake_setup)


def patch_service(monkeypatch: pytest.MonkeyPatch, provider: object) -> None:
    """问答要跑生成，把 service 也换成基于假 provider 的实例。"""

    async def fake_service(db, clock, box):  # noqa: ANN001, ANN202
        from airss.ai import config as ai_config
        from airss.ai.service import AiService

        cfg = ai_config.AiConfig(
            provider="openai_compatible",
            base_url="https://api.example.com/v1",
            models=ModelSettings(default="gpt-4o-mini", embedding=MODEL),
        )
        return AiService(  # type: ignore[arg-type]
            db, config=cfg, box=box, now=clock.now(), provider=provider
        )

    monkeypatch.setattr(kb_routes, "_service", fake_service)


async def upload(client: httpx.AsyncClient, name: str, text: str) -> dict:
    response = await client.post(
        "/api/kb/documents",
        files={"file": (name, text.encode("utf-8"), "text/markdown")},
    )
    assert response.status_code == 201, response.text
    return response.json()


LONG_DOC = (
    "数据库并发写入需要理解 WAL 模式。" * 20
    + "\n\n"
    + "事务隔离级别决定了读写之间能看到什么。" * 20
    + "\n\n"
    + "SQLite 的写锁是库级的，读锁是页级的。" * 20
)


# ---------- 上传 ----------


@pytest.mark.asyncio
async def test_upload_without_embedding_still_stores_document(
    client: httpx.AsyncClient,
) -> None:
    await register(client, "a@example.com")
    body = await upload(client, "笔记.md", LONG_DOC)

    assert body["chunks"] >= 1
    assert body["embedded"] == 0
    assert body["embed_reason"]
    assert body["document"]["title"] == "笔记"
    assert body["document"]["source_type"] == "upload"


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_type(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post(
        "/api/kb/documents", files={"file": ("scan.png", b"\x89PNG", "image/png")}
    )
    assert response.status_code == 400
    assert "不支持这种文件类型" in response.json()["detail"]


@pytest.mark.asyncio
async def test_upload_rejects_empty_file(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post(
        "/api/kb/documents", files={"file": ("a.md", b"", "text/markdown")}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "文件是空的"


@pytest.mark.asyncio
async def test_upload_rejects_pdf_without_magic(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post(
        "/api/kb/documents", files={"file": ("a.pdf", b"not a pdf", "application/pdf")}
    )
    assert response.status_code == 400
    assert "不是有效的 PDF" in response.json()["detail"]


@pytest.mark.asyncio
async def test_document_list_reports_capacity(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    await upload(client, "a.md", LONG_DOC)

    body = (await client.get("/api/kb/documents")).json()
    assert body["total"] == 1
    assert body["capacity"] == 500
    assert body["documents"][0]["chunk_count"] >= 1
    assert body["chunks"] >= 1


@pytest.mark.asyncio
async def test_delete_document_removes_chunks(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    body = await upload(client, "a.md", LONG_DOC)
    document_id = body["document"]["id"]

    response = await client.delete(f"/api/kb/documents/{document_id}")
    assert response.status_code == 200
    assert response.json()["deleted"] is True

    db = db_of(client)
    assert (
        db.write_conn.execute(
            "SELECT COUNT(*) AS n FROM document_chunks WHERE document_id = ?", (document_id,)
        ).fetchone()["n"]
        == 0
    )
    assert (await client.get("/api/kb/documents")).json()["total"] == 0


@pytest.mark.asyncio
async def test_documents_are_isolated_between_users(client: httpx.AsyncClient) -> None:
    await register(client, "admin@example.com")
    body = await upload(client, "私密笔记.md", LONG_DOC)
    document_id = body["document"]["id"]

    await logout(client)
    await register(client, "member@example.com")

    assert (await client.get("/api/kb/documents")).json()["total"] == 0
    # 别人的文档连存在性都不暴露
    assert (await client.delete(f"/api/kb/documents/{document_id}")).status_code == 404
    assert (
        await client.get(f"/api/kb/documents/{document_id}/chunks")
    ).status_code == 404


@pytest.mark.asyncio
async def test_admin_cannot_see_members_documents(client: httpx.AsyncClient) -> None:
    """隔离对管理员同样成立。"""
    await register(client, "admin@example.com")
    await logout(client)
    await register(client, "member@example.com")
    await upload(client, "成员笔记.md", LONG_DOC)
    await logout(client)
    await login(client, "admin@example.com")

    body = (await client.get("/api/kb/documents")).json()
    assert body["total"] == 0


@pytest.mark.asyncio
async def test_capacity_limit_is_enforced(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    db = db_of(client)
    # 直接灌满，不必真的传 500 个文件
    row = db.write_conn.execute("SELECT id FROM users LIMIT 1").fetchone()
    user_id = int(row["id"])
    for index in range(500):
        db.write_conn.execute(
            "INSERT INTO documents (user_id, title, source_type, reason, byte_size, created_at)"
            " VALUES (?, ?, 'upload', 'explicit', 10, '2026-01-01T00:00:00.000000Z')",
            (user_id, f"doc{index}"),
        )
    db.write_conn.commit()

    response = await client.post(
        "/api/kb/documents", files={"file": ("a.md", LONG_DOC.encode(), "text/markdown")}
    )
    assert response.status_code == 409
    assert "500 份上限" in response.json()["detail"]


# ---------- 加入文章 ----------


@pytest.mark.asyncio
async def test_add_article_to_kb_uses_content(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    db = db_of(client)
    row = db.write_conn.execute(
        "INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)"
        " VALUES ('https://a.example/feed', 'https://a.example/feed', '源', 'rss', 'public',"
        " '2026-01-01T00:00:00.000000Z') RETURNING id"
    ).fetchone()
    feed_id = int(row["id"])
    user_id = int(db.write_conn.execute("SELECT id FROM users LIMIT 1").fetchone()["id"])
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, 1, '2026-01-01T00:00:00.000000Z')",
        (user_id, feed_id),
    )
    article_row = db.write_conn.execute(
        "INSERT INTO articles (feed_id, unique_id, title, url, published_at, fetched_at)"
        " VALUES (?, 'u1', '并发写入指南', 'https://a.example/1',"
        " '2026-01-01T00:00:00.000000Z', '2026-01-01T00:00:00.000000Z') RETURNING id",
        (feed_id,),
    ).fetchone()
    article_id = int(article_row["id"])
    db.write_conn.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at)"
        " VALUES (?, '<p>x</p>', ?, 'fetched', '2026-01-01T00:00:00.000000Z')",
        (article_id, LONG_DOC),
    )
    db.write_conn.commit()

    response = await client.post(
        "/api/kb/documents/from-article", json={"article_id": article_id}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "并发写入指南"
    assert body["source_type"] == "article"
    assert body["chunk_count"] >= 1

    # 重复加入不重复建
    again = await client.post(
        "/api/kb/documents/from-article", json={"article_id": article_id}
    )
    assert again.status_code == 201
    assert (await client.get("/api/kb/documents")).json()["total"] == 1


@pytest.mark.asyncio
async def test_add_unknown_article_returns_404(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post("/api/kb/documents/from-article", json={"article_id": 999})
    assert response.status_code == 404


# ---------- 检索 ----------


@pytest.mark.asyncio
async def test_search_disabled_without_embedding(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    body = (await client.get("/api/kb/search", params={"q": "并发"})).json()
    assert body["enabled"] is False
    assert body["hits"] == []


@pytest.mark.asyncio
async def test_search_returns_chunks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "a@example.com")
    provider = FakeProvider()
    patch_setup(monkeypatch, provider)
    await upload(client, "并发笔记.md", LONG_DOC)
    await upload(client, "厨艺.md", "红烧肉要小火慢炖。" * 40)

    body = (await client.get("/api/kb/search", params={"q": "并发写入"})).json()
    assert body["enabled"] is True
    assert body["hits"]
    assert body["hits"][0]["document_title"] == "并发笔记"
    # 上传时的嵌入也会进 queries，检索的是最后一次
    assert provider.queries[-1] == "并发写入"


@pytest.mark.asyncio
async def test_search_never_crosses_users(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "admin@example.com")
    patch_setup(monkeypatch, FakeProvider())
    await upload(client, "管理员的并发笔记.md", LONG_DOC)

    await logout(client)
    await register(client, "member@example.com")
    body = (await client.get("/api/kb/search", params={"q": "并发"})).json()
    assert body["hits"] == []


# ---------- 问答 ----------


@pytest.mark.asyncio
async def test_ask_without_embedding_returns_disabled(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    body = (await client.post("/api/kb/ask", json={"question": "并发怎么写"})).json()
    assert body["enabled"] is False
    assert body["reason"]


@pytest.mark.asyncio
async def test_ask_rejects_empty_question(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    response = await client.post("/api/kb/ask", json={"question": "  "})
    assert response.status_code == 400
    assert response.json()["detail"] == "请先输入问题"


@pytest.mark.asyncio
async def test_ask_returns_answer_with_citations(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "a@example.com")
    provider = FakeProvider()
    patch_setup(monkeypatch, provider)
    patch_service(monkeypatch, provider)
    await upload(client, "并发笔记.md", LONG_DOC)

    body = (await client.post("/api/kb/ask", json={"question": "并发写入要注意什么"})).json()
    assert body["enabled"] is True, body
    assert body["answer"]
    assert body["citations"]
    assert body["citations"][0]["document_title"] == "并发笔记"
    assert body["citations"][0]["index"] == 1
    assert body["citations"][0]["text"]


@pytest.mark.asyncio
async def test_ask_without_hits_does_not_call_model(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "a@example.com")
    provider = FakeProvider()
    patch_setup(monkeypatch, provider)
    calls: list[str] = []

    def boom(db, clock, box):  # noqa: ANN001, ANN202
        calls.append("called")
        raise AssertionError("没有命中片段时不该调用生成模型")

    monkeypatch.setattr(kb_routes, "_service", boom)

    body = (await client.post("/api/kb/ask", json={"question": "完全无关的问题"})).json()
    assert body["enabled"] is True
    assert "没有找到" in body["answer"]
    assert calls == []


# ---------- 重建 ----------


@pytest.mark.asyncio
async def test_rebuild_reports_disabled_without_embedding(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    body = (await client.post("/api/kb/rebuild")).json()
    assert body["embedded"] == 0
    assert body["reason"]


@pytest.mark.asyncio
async def test_rebuild_embeds_missing_chunks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "a@example.com")
    # 先在没有向量服务时上传，片段没有向量
    await upload(client, "并发笔记.md", LONG_DOC)

    provider = FakeProvider()
    patch_setup(monkeypatch, provider)
    body = (await client.post("/api/kb/rebuild")).json()
    assert body["embedded"] >= 1
    assert body["failed"] == 0

    # 再跑一次没有待办的片段
    again = (await client.post("/api/kb/rebuild")).json()
    assert again["embedded"] == 0


@pytest.mark.asyncio
async def test_kb_endpoints_require_login(client: httpx.AsyncClient) -> None:
    for path in ["/api/kb/documents", "/api/kb/search"]:
        assert (await client.get(path)).status_code == 401
    assert (await client.post("/api/kb/ask", json={"question": "x"})).status_code == 401
