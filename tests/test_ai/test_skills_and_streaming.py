"""内置 SKILL 注册表、模型动态切换、以及知识库/批量流式问答测试。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.ai import config as ai_config
from airss.ai import service as ai_service
from airss.ai.prompts import ARTICLE_QA
from airss.ai.skills import SKILLS, apply_skill_prompt, default_skill_id, get_skill, list_skills
from airss.config import Config
from airss.main import create_app
from tests.fake_upstream import FakeUpstream, openai_stream
from tests.test_ai_features import configure, db_of, login_admin, seed_article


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


def test_builtin_skills_are_well_formed_and_applied_safely() -> None:
    assert len(SKILLS) >= 6
    assert default_skill_id("article") == "general_reading"
    assert default_skill_id("kb") == "kb_evidence_audit"
    assert default_skill_id("batch") == "batch_intelligence"

    briefing = get_skill("news_briefing")
    assert briefing is not None
    prompt = apply_skill_prompt(ARTICLE_QA, "news_briefing")
    assert "article-qa-v2+news_briefing@" in prompt.version
    assert "快讯与政策速览" in prompt.system
    assert "编号形如 [1]、[2]" in prompt.system
    assert apply_skill_prompt(ARTICLE_QA, "non-existent-skill") == ARTICLE_QA
    assert all("batch" in s.contexts for s in list_skills("batch"))


@pytest.mark.asyncio
async def test_skills_and_models_endpoints(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)

    skills_res = await client.get("/api/ai/skills")
    assert skills_res.status_code == 200
    skills_body = skills_res.json()
    assert len(skills_body["skills"]) == len(SKILLS)
    assert skills_body["default_by_context"]["article"] == "general_reading"

    status_res = await client.get("/api/ai/status")
    assert status_res.status_code == 200
    status_body = status_res.json()
    assert status_body["chat_model"] == "gpt-4o-mini"
    assert "gpt-4o-mini" in status_body["configured_models"]

    # 刷新模型清单时应合并网关返回的模型
    upstream = FakeUpstream(
        lambda r: httpx.Response(200, json={"data": [{"id": "deepseek-v4.1-flash-free"}, {"id": "gpt-4o-mini"}]})
    )
    original = ai_config.build_provider
    monkeypatch.setattr(
        "airss.api.ai_reader_routes.ai_config.build_provider",
        lambda cfg, *, feature="", client=None: original(cfg, feature=feature, client=upstream.client),
    )

    models_res = await client.get("/api/ai/models?refresh=true")
    assert models_res.status_code == 200
    models_body = models_res.json()
    assert models_body["source"] == "gateway"
    assert "deepseek-v4.1-flash-free" in models_body["models"]
    assert "gpt-4o-mini" in models_body["models"]


@pytest.mark.asyncio
async def test_article_stream_respects_skill_and_model_override(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    await configure(client)
    article_id = seed_article(
        client,
        body="湖北省政府新闻办举行发布会，推进托育综合服务中心建设，目标2030年达到17.5%。",
    )

    seen_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content))
        return openai_stream(["### 政策要点\n", "- 目标 17.5% [1]。"])

    upstream = FakeUpstream(handler)
    original = ai_config.build_provider
    monkeypatch.setattr(
        ai_service,
        "build_provider",
        lambda cfg, *, feature, client=None: original(cfg, feature=feature, client=upstream.client),
    )

    response = await client.post(
        f"/api/ai/articles/{article_id}/ask/stream",
        json={
            "question": "梳理指标",
            "skill": "news_briefing",
            "model": "deepseek-v4.1-flash-free",
        },
    )
    assert response.status_code == 200
    assert seen_payloads[0]["model"] == "deepseek-v4.1-flash-free"
    system_msg = seen_payloads[0]["messages"][0]["content"]  # type: ignore[index]
    assert "快讯与政策速览" in system_msg
    assert "event: meta" in response.text
    assert "deepseek-v4.1-flash-free" in response.text
    assert "event: citations" in response.text

    # 非法空白字符模型名应被 400 拒绝
    bad = await client.post(
        f"/api/ai/articles/{article_id}/ask/stream",
        json={"question": "hi", "model": "bad model\n"},
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_batch_ask_stream_analyzes_articles_without_embedding(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    # 故意不配向量模型：批量分析应直接读取文章并流式返回
    await client.put(
        "/api/admin/ai/config",
        json={
            "provider": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
            "models": {"default": "gpt-4o-mini"},
        },
    )
    a1 = seed_article(client, body="第一篇关于大模型推理优化与 KV Cache 压缩的实战总结。")
    a2 = seed_article(client, body="第二篇关于金融市场利率变化与流动性观察的报告。")

    seen_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content))
        return openai_stream(["### 主线归并\n", "- 推理优化 [1]\n", "- 利率观察 [2]"])

    upstream = FakeUpstream(handler)
    original = ai_config.build_provider
    monkeypatch.setattr(
        ai_service,
        "build_provider",
        lambda cfg, *, feature, client=None: original(cfg, feature=feature, client=upstream.client),
    )

    response = await client.post(
        "/api/ai/batch/ask/stream",
        json={
            "question": "总结近期文章主线",
            "article_ids": [a1, a2],
            "skill": "batch_intelligence",
            "model": "gpt-4o",
        },
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert seen_payloads[0]["model"] == "gpt-4o"
    assert "多篇情报聚合" in seen_payloads[0]["messages"][0]["content"]  # type: ignore[index]
    assert "event: citations" in response.text
    assert str(a1) in response.text
    assert str(a2) in response.text


@pytest.mark.asyncio
async def test_kb_ask_stream_emits_chunks_and_citations(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from airss.ai.types import Chunk, Usage
    from tests.test_kb_http import LONG_DOC, FakeProvider, patch_service, patch_setup, upload

    class StreamingFakeProvider(FakeProvider):
        async def stream(self, messages, *, max_tokens=None, temperature=0.3):  # noqa: ANN001, ANN202
            _ = (messages, max_tokens, temperature)
            yield Chunk(text="### 循证结论\n")
            yield Chunk(text="- 并发写入需开启 WAL [1]。")
            yield Chunk(done=True, usage=Usage(input_tokens=10, output_tokens=8))

    await login_admin(client)
    provider = StreamingFakeProvider()
    patch_setup(monkeypatch, provider)
    patch_service(monkeypatch, provider)
    await upload(client, "并发笔记.md", LONG_DOC)

    response = await client.post(
        "/api/kb/ask/stream",
        json={
            "question": "并发写入要注意什么",
            "skill": "kb_evidence_audit",
            "model": "gpt-4o",
        },
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert "event: meta" in response.text
    assert "event: citations" in response.text
    assert "并发笔记" in response.text
