"""第 10 组：摘要缓存、翻译、问答引用、批量总结、用量面板。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.ai import cache as ai_cache
from airss.ai import citations as ai_citations
from airss.ai.types import FEATURE_SUMMARY
from airss.auth.tokens import COOKIE_NAME
from airss.config import Config
from airss.main import create_app
from tests.fake_upstream import FakeUpstream, openai_completion, openai_stream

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


def db_of(client: httpx.AsyncClient):
    return client._transport.app.state.db  # type: ignore[attr-defined]


async def login_admin(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": "admin@example.com", "password": STRONG}
    )
    assert response.status_code == 201


async def configure(client: httpx.AsyncClient, base_url: str = "https://api.example.com/v1") -> None:
    response = await client.put(
        "/api/admin/ai/config",
        json={
            "provider": "openai_compatible",
            "base_url": base_url,
            "api_key": "sk-test",
            "models": {"default": "gpt-4o-mini", "embedding": "text-embedding-3-small"},
        },
    )
    assert response.status_code == 200, response.text


_FEED_SEQ = [0]


def seed_article(client: httpx.AsyncClient, *, body: str | None = None) -> int:
    """塞一个源、一篇文章（可选正文），让管理员订阅。每次用不同 URL。"""
    db = db_of(client)
    now = "2026-01-01T00:00:00.000000Z"
    _FEED_SEQ[0] += 1
    url = f"https://a{_FEED_SEQ[0]}.example/feed"
    user_id = int(db.write_conn.execute("SELECT id FROM users ORDER BY id").fetchone()["id"])
    feed_row = db.write_conn.execute(
        """
        INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)
        VALUES (?, ?, '源A', 'rss', 'public', ?)
        RETURNING id
        """,
        (url, url, now),
    ).fetchone()
    feed_id = int(feed_row["id"])
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, 1, ?)",
        (user_id, feed_id, now),
    )
    article_row = db.write_conn.execute(
        """
        INSERT INTO articles (feed_id, unique_id, title, summary, published_at, fetched_at)
        VALUES (?, ?, '测试文章', '这是摘要内容', ?, ?) RETURNING id
        """,
        (feed_id, f"u{_FEED_SEQ[0]}", now, now),
    ).fetchone()
    article_id = int(article_row["id"])
    if body is not None:
        db.write_conn.execute(
            "INSERT INTO article_contents (article_id, html, text, source, fetched_at)"
            " VALUES (?, ?, ?, 'feed', ?)",
            (article_id, f"<p>{body}</p>", body, now),
        )
    db.write_conn.commit()
    return article_id


def seed_article_with_legacy_content(client: httpx.AsyncClient, *, html: str) -> int:
    """塞一篇只有 html、text 为 NULL 的文章（v9 之前入库的老数据长这样）。"""
    article_id = seed_article(client)
    db = db_of(client)
    db.write_conn.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at)"
        " VALUES (?, ?, NULL, 'feed', '2026-01-01T00:00:00.000000Z')",
        (article_id, html),
    )
    db.write_conn.commit()
    return article_id


def fake_service(monkeypatch: pytest.MonkeyPatch, response_text: str = "摘要结果") -> FakeUpstream:
    """让 build_provider 造出打假上游的 provider。

    直接替换 httpx.AsyncClient 不够——provider 内部自己 new 客户端。
    这里替换 build_provider，让它在构造时注入 MockTransport。
    """
    upstream = FakeUpstream(lambda request: openai_completion(response_text))
    # service.py 里是 `from airss.ai.config import build_provider`，
    # 所以要打在 service 这个名字上，打在 config 上不生效
    from airss.ai import config as ai_config
    from airss.ai import service as ai_service

    original = ai_config.build_provider

    def patched(cfg, *, feature, client=None):  # noqa: ANN001, ANN202
        return original(cfg, feature=feature, client=upstream.client)

    monkeypatch.setattr(ai_service, "build_provider", patched)
    return upstream


@pytest.mark.asyncio
async def test_summary_uses_cache_on_second_request(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="正文内容足够长。" * 30)
    upstream = fake_service(monkeypatch)

    first = await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert first.status_code == 200
    assert first.json()["enabled"] is True
    assert first.json()["cached"] is False
    assert upstream.calls == 1

    second = await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert second.json()["cached"] is True
    assert upstream.calls == 1, "第二次不该再打上游"


@pytest.mark.asyncio
async def test_summary_reads_body_from_html_when_text_is_missing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """老数据只写了 html，text 列是 NULL。

    这种情况下摘要不能退回 RSS 摘要——RSS 那几百字和全文差得远，模型
    只能给出泛泛的结论。读取侧要把 html 摊成纯文本补齐。
    """
    await login_admin(client)
    await configure(client)
    article_id = seed_article_with_legacy_content(
        client,
        html="<p>第一段讲的是芯片代工的产能缺口，订单已经排到明年。</p>"
        "<p>第二段讲的是上游设备交期，同样受限于产能。</p>",
    )
    upstream = fake_service(monkeypatch)

    response = await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert response.status_code == 200
    assert response.json()["text"] == "摘要结果"

    # 喂给模型的是正文，不是 RSS 摘要
    import json as json_lib

    sent = json_lib.loads(upstream.requests[-1].content)
    prompt = sent["messages"][-1]["content"]
    assert "芯片代工的产能缺口" in prompt
    assert "这是摘要内容" not in prompt


@pytest.mark.asyncio
async def test_refresh_bypasses_cache(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="正文内容足够长。" * 30)
    upstream = fake_service(monkeypatch)

    await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert upstream.calls == 1

    again = await client.post(
        f"/api/ai/articles/{article_id}/summary", json={"refresh": True}
    )
    assert again.json()["cached"] is False
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_detailed_summary_uses_different_cache_key(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """详细与简要提示词版本不同，必须各存一份。"""
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="正文内容足够长。" * 30)
    upstream = fake_service(monkeypatch)

    await client.post(f"/api/ai/articles/{article_id}/summary", json={"detailed": False})
    await client.post(f"/api/ai/articles/{article_id}/summary", json={"detailed": True})
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_translate_reuses_cache_and_target_language(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="Body text long enough to translate." * 10)
    upstream = fake_service(monkeypatch, "这是译文")

    first = await client.post(f"/api/ai/articles/{article_id}/translate", json={})
    assert first.json()["text"] == "这是译文"
    assert upstream.calls == 1

    # 同一目标语言（默认来自配置）再请求命中缓存
    again = await client.post(f"/api/ai/articles/{article_id}/translate", json={})
    assert again.json()["cached"] is True
    assert upstream.calls == 1

    # 换目标语言必须重新生成
    other = await client.post(
        f"/api/ai/articles/{article_id}/translate", json={"target_language": "English"}
    )
    assert other.json()["cached"] is False
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_ask_empty_question_is_400_even_without_ai(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    article_id = seed_article(client, body="正文")
    response = await client.post(
        f"/api/ai/articles/{article_id}/ask", json={"question": "   "}
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_ask_without_config_degrades(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    article_id = seed_article(client, body="正文")
    response = await client.post(
        f"/api/ai/articles/{article_id}/ask", json={"question": "讲了什么"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["answer"] == ""


@pytest.mark.asyncio
async def test_ask_returns_citations_mapped_to_paragraphs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(
        client,
        body=(
            "第一段讲数据库并发写入的问题与解决方案，内容需要足够长才会独立成段。\n\n"
            "第二段讲索引维护成本，同样需要足够多的字才能成为独立的一段。"
        ),
    )
    # 模型回答引用第 2 段；坏编号 9 应被丢弃
    fake_service(monkeypatch, "这个问题在第二段有说明「原文」[2]，另见 [9]。")

    response = await client.post(
        f"/api/ai/articles/{article_id}/ask", json={"question": "哪里讲了索引"}
    )
    assert response.status_code == 200
    body = response.json()
    cited = {item["index"]: item["text"] for item in body["citations"]}
    assert list(cited) == [2]
    assert "索引维护成本" in cited[2]


@pytest.mark.asyncio
async def test_ask_stream_emits_citations_after_text(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """流式问答只能全文结束后才能确定引用，所以引用单独发一帧。"""
    await login_admin(client)
    await configure(client)
    article_id = seed_article(
        client,
        body=(
            "第一段讲数据库并发写入的问题与解决方案，内容需要足够长才会独立成段。\n\n"
            "第二段讲索引维护成本，同样需要足够多的字才能成为独立的一段。"
        ),
    )
    # 把 complete 换成流式响应
    from airss.ai import config as ai_config
    from airss.ai import service as ai_service

    upstream = FakeUpstream(
        lambda request: openai_stream(["这个问题在第二段", "有说明「原文」[2]。"])
    )
    original = ai_config.build_provider

    def patched(cfg, *, feature, client=None):  # noqa: ANN001, ANN202
        return original(cfg, feature=feature, client=upstream.client)

    monkeypatch.setattr(ai_service, "build_provider", patched)

    response = await client.post(
        f"/api/ai/articles/{article_id}/ask/stream",
        json={"question": "哪里讲了索引"},
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]

    frames = [
        block for block in response.text.split("\n\n") if block and not block.startswith(":")
    ]
    assert any("这个问题在第二段" in frame for frame in frames)

    citation_frames = [frame for frame in frames if frame.startswith("event: citations")]
    assert len(citation_frames) == 1
    payload = json.loads(citation_frames[0].split("data: ", 1)[1].strip())
    assert [item["index"] for item in payload["citations"]] == [2]
    assert "索引维护成本" in payload["citations"][0]["text"]


@pytest.mark.asyncio
async def test_ask_stream_is_503_without_ai(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    article_id = seed_article(client, body="正文" * 40)
    response = await client.post(
        f"/api/ai/articles/{article_id}/ask/stream", json={"question": "讲了什么"}
    )
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_ask_passes_history_to_prompt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="正文" * 40)
    fake_service(monkeypatch)

    response = await client.post(
        f"/api/ai/articles/{article_id}/ask",
        json={
            "question": "接着说",
            "history": [
                {"role": "user", "content": "第一问"},
                {"role": "assistant", "content": "第一答"},
            ],
        },
    )
    # 请求不该因为多了历史字段而失败
    assert response.status_code == 200
    assert response.json()["enabled"] is True


@pytest.mark.asyncio
async def test_history_is_capped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """历史超过上限时只保留最近的，避免挤掉正文。"""
    from airss.api import ai_reader_routes

    turns = [
        ai_reader_routes.Turn(role="user" if i % 2 == 0 else "assistant", content=f"第{i}轮")
        for i in range(50)
    ]
    rendered = ai_reader_routes._render_history(turns)
    assert "第0轮" not in rendered
    assert "第49轮" in rendered
    assert rendered.count("\n") == ai_reader_routes.MAX_HISTORY_TURNS - 1


@pytest.mark.asyncio
async def test_summary_without_body_returns_422(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    await configure(client)
    # 无正文、无摘要 → 无法生成
    db = db_of(client)
    now = "2026-01-01T00:00:00.000000Z"
    user_id = int(db.write_conn.execute("SELECT id FROM users ORDER BY id").fetchone()["id"])
    feed_row = db.write_conn.execute(
        "INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)"
        " VALUES ('https://b.example/f', 'https://b.example/f', 'B', 'rss', 'public', ?) RETURNING id",
        (now,),
    ).fetchone()
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, 1, ?)",
        (user_id, int(feed_row["id"]), now),
    )
    article_row = db.write_conn.execute(
        "INSERT INTO articles (feed_id, unique_id, title, published_at, fetched_at)"
        " VALUES (?, 'u2', '空文章', ?, ?) RETURNING id",
        (int(feed_row["id"]), now, now),
    ).fetchone()
    db.write_conn.commit()

    response = await client.post(
        f"/api/ai/articles/{int(article_row['id'])}/summary", json={}
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_batch_summary_maps_then_reduces(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    for _ in range(3):
        seed_article(client, body="正文" * 60)

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        payload = json.loads(request.content)
        prompt = payload["messages"][-1]["content"]
        seen.append(prompt)
        # 归纳阶段提示词里带「重点事件」，map 阶段返回摘要
        text = "重点事件：某事发生。\n其余速览：无。" if "重点事件" in prompt else "单篇摘要"
        return openai_completion(text)

    upstream = FakeUpstream(handler)
    from airss.ai import config as ai_config
    from airss.ai import service as ai_service

    original = ai_config.build_provider
    monkeypatch.setattr(
        ai_service,
        "build_provider",
        lambda cfg, *, feature, client=None: original(
            cfg, feature=feature, client=upstream.client
        ),
    )

    response = await client.post("/api/ai/batch", json={"filter": "all", "limit": 5})
    assert response.status_code == 200
    job_id = response.json()["id"]

    for _ in range(200):
        job = await client.get(f"/api/ai/jobs/{job_id}")
        if job.json()["status"] in {"done", "failed"}:
            break
        await asyncio.sleep(0.02)

    body = job.json()
    assert body["status"] == "done", body
    assert body["progress"] == body["total"]
    assert "重点事件" in (body["result"] or "")
    assert sum(1 for prompt in seen if "重点事件" in prompt) == 1


@pytest.mark.asyncio
async def test_batch_summary_does_not_change_read_state(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    seed_article(client, body="正文" * 60)
    fake_service(monkeypatch)

    before = db_of(client).write_conn.execute(
        "SELECT COUNT(*) AS n FROM user_article_state WHERE is_read = 1"
    ).fetchone()["n"]

    response = await client.post("/api/ai/batch", json={"filter": "all", "limit": 5})
    job_id = response.json()["id"]
    for _ in range(200):
        job = await client.get(f"/api/ai/jobs/{job_id}")
        if job.json()["status"] in {"done", "failed"}:
            break
        await asyncio.sleep(0.02)

    after = db_of(client).write_conn.execute(
        "SELECT COUNT(*) AS n FROM user_article_state WHERE is_read = 1"
    ).fetchone()["n"]
    assert after == before == 0


@pytest.mark.asyncio
async def test_batch_requires_ai_config(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    seed_article(client, body="正文")
    response = await client.post("/api/ai/batch", json={})
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_batch_with_empty_range_is_400(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    fake_service(monkeypatch)
    response = await client.post("/api/ai/batch", json={"filter": "favorite"})
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_job_of_other_user_is_404(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    seed_article(client, body="正文" * 60)
    fake_service(monkeypatch)

    created = await client.post("/api/ai/batch", json={"filter": "all"})
    job_id = created.json()["id"]

    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )
    response = await client.get(f"/api/ai/jobs/{job_id}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_jobs_are_marked_failed_on_restart(tmp_path: Path) -> None:
    """上一个进程留下的 running 任务不该让前端永远等下去。"""
    from airss.job import store as job_store
    from airss.store import Database, migrate

    db = Database(tmp_path / "t.db")
    db.connect()
    try:
        migrate(db.write_conn)
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.write_conn.execute(
            "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at)"
            " VALUES ('a@b.c', 'a@b.c', '', 'x', 'admin', ?)",
            ("2026-01-01T00:00:00.000000Z",),
        )
        db.write_conn.commit()
        job = await job_store.create(db, kind="batch_summary", user_id=1, now=now)
        await job_store.update(db, job.id, now=now, status=job_store.STATUS_RUNNING)

        assert await job_store.mark_interrupted(db, now=now) == 1
        reloaded = await job_store.get(db, job.id, user_id=1)
        assert reloaded is not None
        assert reloaded.status == job_store.STATUS_FAILED
        assert reloaded.error and "中断" in reloaded.error
    finally:
        db.close()


@pytest.mark.asyncio
async def test_usage_panel_matches_recorded_calls(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(client, body="正文" * 60)
    upstream = fake_service(monkeypatch, "摘要")

    await client.post(f"/api/ai/articles/{article_id}/summary", json={})
    assert upstream.calls == 1

    response = await client.get("/api/admin/ai/usage")
    assert response.status_code == 200
    body = response.json()
    summary = {item["feature"]: item for item in body["features"]}
    assert summary["summary"]["calls"] == 1
    assert summary["summary"]["input_tokens"] > 0
    assert body["month_spent_micros"] > 0


@pytest.mark.asyncio
async def test_usage_is_admin_only(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )
    response = await client.get("/api/admin/ai/usage")
    assert response.status_code == 403


def test_number_paragraphs_merges_short_lines() -> None:
    body = "这是正文第一段，长度足够独立成段。\n\n短行\n\n这是第二段正文，长度也足够独立成段。"
    numbered = ai_citations.number_paragraphs(body)
    assert len(numbered.passages) == 2
    assert "短行" in numbered.passages[0].text
    assert numbered.rendered.startswith("[1] ")


def test_cited_indices_are_deduped_in_order() -> None:
    assert ai_citations.cited_indices("见[2] 与 [1]，又说[2]") == [2, 1]


def test_cache_key_includes_prompt_version() -> None:
    base = ai_cache.cache_key(
        content_hash_value="h", feature=FEATURE_SUMMARY, model="m", prompt_version="v1"
    )
    other = ai_cache.cache_key(
        content_hash_value="h", feature=FEATURE_SUMMARY, model="m", prompt_version="v2"
    )
    assert base != other
