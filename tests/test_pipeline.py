"""入库管线与配套功能的测试。

覆盖本轮补上的四个缺口：

- `Pipeline.run_once` 真的会把向量、标签、标题译文补进库——此前
  `index.embed_pending` / `enrich.enrich_pending` / `titles.translate_pending`
  只在单元测试里被直接调用，生产抓取路径没有任何调用点
- `GET /api/articles?tag=` 标签筛选
- 实体的忽略与合并
- 换 embedding 模型后旧向量失效、`POST /api/admin/ai/reindex` 能补回来
"""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from airss.ai import config as ai_config
from airss.ai import titles as ai_titles
from airss.ai.config import AiConfig, ModelSettings
from airss.ai.crypto import SecretBox
from airss.ai.service import AiResult
from airss.ai.types import Completion, ProviderError, Usage
from airss.config import Config
from airss.main import create_app
from airss.search import enrich, index, pipeline as search_pipeline, vectors
from airss.store.clock import FrozenClock

STRONG = "a-long-enough-password"
MODEL = "text-embedding-3-small"
NEW_MODEL = "text-embedding-3-large"
EMBED_DIM = 8


# ---- 夹具 ----


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    config = Config(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "no-static",
        cookie_secure=False,
    )
    app = create_app(config)
    async with app.router.lifespan_context(app):
        # 后台调度会在测试中途触发抓取与管线，让断言时序不可控
        await app.state.scheduler.stop()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def db_of(client: httpx.AsyncClient) -> Any:
    return client._transport.app.state.db  # type: ignore[attr-defined]


def box_of(client: httpx.AsyncClient) -> SecretBox:
    return client._transport.app.state.secret_box  # type: ignore[attr-defined]


def clock_of(client: httpx.AsyncClient) -> FrozenClock:
    return client._transport.app.state.clock  # type: ignore[attr-defined]


async def login_admin(client: httpx.AsyncClient) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": "admin@example.com", "password": STRONG}
    )
    assert response.status_code == 201
    return int(response.json()["id"])


def seed_articles(client: httpx.AsyncClient, titles: list[str]) -> list[int]:
    """塞一个公共源、若干文章，并让第一个用户订阅。"""
    db = db_of(client)
    now = "2026-01-01T00:00:00.000000Z"
    user_id = int(db.write_conn.execute("SELECT id FROM users ORDER BY id").fetchone()["id"])
    feed_row = db.write_conn.execute(
        """
        INSERT INTO feeds (url, url_normalized, title, source_type, visibility, created_at)
        VALUES ('https://a.example/feed', 'https://a.example/feed', '源A', 'rss', 'public', ?)
        RETURNING id
        """,
        (now,),
    ).fetchone()
    feed_id = int(feed_row["id"])
    db.write_conn.execute(
        "INSERT INTO subscriptions (user_id, feed_id, category, position, unread_count, created_at)"
        " VALUES (?, ?, '', 0, ?, ?)",
        (user_id, feed_id, len(titles), now),
    )
    ids: list[int] = []
    for title in titles:
        row = db.write_conn.execute(
            """
            INSERT INTO articles (feed_id, unique_id, title, summary, published_at, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (feed_id, f"u:{title}", title, f"{title} 的摘要内容足够长", now, now),
        ).fetchone()
        ids.append(int(row["id"]))
    db.write_conn.commit()
    return ids


async def enable_ai(
    client: httpx.AsyncClient,
    *,
    embedding: str = MODEL,
    tagging: bool = False,
    auto_translate: bool = False,
    target_language: str = "简体中文",
    tagging_interval_minutes: int = 0,
    tagging_max_per_run: int = 20,
    tagging_daily_limit: int = 0,
) -> AiConfig:
    """写配置。走真正的 save 路径，保证加密与序列化一致。

    标签抽取的间隔默认写成 0：多数用例要在同一进程里连跑几轮验证「不会重复
    抽取」，而生产默认的 60 分钟节流会让第二轮直接被跳过，测不到想测的东西。
    """
    cfg = AiConfig(
        provider="openai_compatible",
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        models=ModelSettings(default="gpt-4o-mini", embedding=embedding),
        auto_translate_titles=auto_translate,
        target_language=target_language,
        tagging_enabled=tagging,
        tagging_interval_minutes=tagging_interval_minutes,
        tagging_max_per_run=tagging_max_per_run,
        tagging_daily_limit=tagging_daily_limit,
    )
    await ai_config.save(db_of(client), box_of(client), cfg)
    return cfg


async def load_cfg(client: httpx.AsyncClient) -> AiConfig:
    return await ai_config.load(db_of(client), box_of(client))


def unit(*values: float) -> list[float]:
    padded = list(values) + [0.0] * (EMBED_DIM - len(values))
    norm = math.sqrt(sum(v * v for v in padded)) or 1.0
    return [v / norm for v in padded]


class FakeEmbeddingProvider:
    """按关键词映射到固定向量，并记录调用。"""

    def __init__(self, table: dict[str, list[float]] | None = None) -> None:
        self.table = table or {}
        self.calls: list[list[str]] = []

    def vector_for(self, text: str) -> list[float]:
        for key, value in self.table.items():
            if key in text:
                return list(value)
        return [0.1] * EMBED_DIM

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self.vector_for(text) for text in texts]

    async def complete(self, messages: Any, *, max_tokens: Any = None, temperature: float = 0.3) -> Any:
        raise ProviderError("不该走补全接口")

    def stream(self, messages: Any, *, max_tokens: Any = None, temperature: float = 0.3) -> Any:
        raise ProviderError("不该走补全接口")


class FakeCompletionProvider:
    """对任何输入返回固定文本，用来做标签抽取与标题翻译。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[list[dict[str, str]]] = []

    async def complete(
        self, messages: Any, *, max_tokens: Any = None, temperature: float = 0.3
    ) -> Completion:
        self.calls.append(list(messages))
        return Completion(
            text=self.text,
            model="gpt-4o-mini",
            usage=Usage(input_tokens=10, output_tokens=5),
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise ProviderError("不该走向量接口")

    def stream(self, messages: Any, *, max_tokens: Any = None, temperature: float = 0.3) -> Any:
        raise ProviderError("不该走补全接口")


class FakeService:
    """只实现 titles / enrich 用到的那部分接口。"""

    def __init__(self, config: AiConfig, provider: FakeCompletionProvider) -> None:
        self.config = config
        self._provider = provider

    @property
    def configured(self) -> bool:
        return self.config.configured

    async def run(
        self,
        *,
        feature: str,
        prompt: Any,
        values: dict[str, str],
        cache_content: str | None = None,
        max_tokens: int = 1200,
        use_cache: bool = True,
        lang: str = "",
    ) -> AiResult:
        completion = await self._provider.complete(
            [{"role": "user", "content": prompt.render(**values)}], max_tokens=max_tokens
        )
        return AiResult(
            text=completion.text,
            model=completion.model,
            usage=completion.usage,
            cached=False,
            truncated=False,
        )


# ---- 管线：向量 ----


@pytest.mark.asyncio
async def test_pipeline_embeds_new_articles(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配了向量模型，`run_once` 就该把缺口补上——"入库即建索引"的落点。"""
    await login_admin(client)
    ids = seed_articles(client, ["数据库并发写入", "前端构建优化"])
    await enable_ai(client, embedding=MODEL)

    provider = FakeEmbeddingProvider({"数据库": unit(1, 0, 0), "前端": unit(0, 1, 0)})
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: provider
    )

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert result.embedded == len(ids), result.reason
    assert await vectors.count_vectors(db_of(client), model=MODEL) == len(ids)
    assert await vectors.count_missing(db_of(client), model=MODEL) == 0
    # 每篇文章的正文与标题都进了 embedding 输入
    assert all(len(batch) <= search_pipeline.EMBED_LIMIT for batch in provider.calls)


@pytest.mark.asyncio
async def test_pipeline_is_noop_without_ai(client: httpx.AsyncClient) -> None:
    """没配 AI 时管线必须立刻返回，不报错也不调模型。"""
    await login_admin(client)
    seed_articles(client, ["随便一篇"])

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert (result.embedded, result.enriched, result.translated) == (0, 0, 0)
    assert result.reason == "未配置 AI 服务"


@pytest.mark.asyncio
async def test_pipeline_survives_provider_failure(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """向量服务挂了不能让整轮管线抛异常——调度循环还在后面等着跑。"""
    await login_admin(client)
    seed_articles(client, ["上游故障"])
    await enable_ai(client, embedding=MODEL)

    class Boom:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            raise ProviderError("上游挂了")

    monkeypatch.setattr(ai_config, "build_provider", lambda cfg, *, feature, client=None: Boom())

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert result.embedded == 0
    assert await vectors.count_vectors(db_of(client), model=MODEL) == 0


@pytest.mark.asyncio
async def test_pipeline_runs_enrichment_when_enabled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开启内容增强后，标签与实体应当由管线写进库。"""
    await login_admin(client)
    ids = seed_articles(client, ["SQLite 的并发写入"])
    cfg = await enable_ai(client, embedding=MODEL, tagging=True)

    payload = '{"tags": ["数据库"], "entities": [{"name": "SQLite", "kind": "product"}]}'
    provider = FakeCompletionProvider(payload)
    service = FakeService(cfg, provider)

    async def fake_service_for(db: Any, box: Any, *, now: datetime, config: Any = None) -> Any:
        return service

    monkeypatch.setattr(search_pipeline, "service_for", fake_service_for)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert result.enriched == 1
    tags = await enrich.list_tags(db_of(client), user_id=1)
    assert "数据库" in [name for name, _ in tags]
    rows = await enrich.list_entities(db_of(client), user_id=1)
    assert [row.name for row in rows] == ["SQLite"]


@pytest.mark.asyncio
async def test_empty_extraction_is_not_retried(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型没抽出东西也是有效结论：不能每轮都重试，那是持续烧钱。"""
    await login_admin(client)
    seed_articles(client, ["一篇没什么可抽的文章"])
    cfg = await enable_ai(client, embedding=MODEL, tagging=True)

    provider = FakeCompletionProvider('{"tags": [], "entities": []}')
    service = FakeService(cfg, provider)

    async def fake_service_for(db: Any, box: Any, *, now: datetime, config: Any = None) -> Any:
        return service

    monkeypatch.setattr(search_pipeline, "service_for", fake_service_for)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    first = await pipe.run_once()
    assert first.enriched == 1
    assert len(provider.calls) == 1

    second = await pipe.run_once()
    assert second.enriched == 0
    # 关键：第二轮没有再调模型
    assert len(provider.calls) == 1

    pending = await enrich.articles_needing_extraction(db_of(client))
    assert pending == []


@pytest.mark.asyncio
async def test_deleting_tag_does_not_bring_it_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用户手工删掉的标签，下一轮抽取不该又加回来。"""
    await login_admin(client)
    ids = seed_articles(client, ["会被打标签的文章"])
    cfg = await enable_ai(client, embedding=MODEL, tagging=True)

    provider = FakeCompletionProvider('{"tags": ["噪声"], "entities": []}')
    service = FakeService(cfg, provider)

    async def fake_service_for(db: Any, box: Any, *, now: datetime, config: Any = None) -> Any:
        return service

    monkeypatch.setattr(search_pipeline, "service_for", fake_service_for)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    await pipe.run_once()
    assert [name for name, _ in await enrich.list_tags(db_of(client), user_id=1)] == ["噪声"]

    assert await enrich.delete_tag(db_of(client), article_id=ids[0], tag="噪声") is True

    # 再跑两轮，标签必须保持删除状态
    await pipe.run_once()
    await pipe.run_once()
    assert await enrich.list_tags(db_of(client), user_id=1) == []


# ---- 标签抽取的限速与每日上限 ----


def _stub_tagging(
    monkeypatch: pytest.MonkeyPatch, cfg: AiConfig, payload: str
) -> FakeCompletionProvider:
    """把 service 换成固定返回的假实现，标签用例都这么用。"""
    provider = FakeCompletionProvider(payload)
    service = FakeService(cfg, provider)

    async def fake_service_for(db: Any, box: Any, *, now: datetime, config: Any = None) -> Any:
        return service

    monkeypatch.setattr(search_pipeline, "service_for", fake_service_for)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )
    return provider


@pytest.mark.asyncio
async def test_tagging_interval_blocks_second_run(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """间隔没到，第二轮巡检不该再发请求——每篇都是一次完整对话调用。"""
    await login_admin(client)
    seed_articles(client, ["第一篇文章", "第二篇文章"])
    cfg = await enable_ai(
        client, embedding=MODEL, tagging=True, tagging_interval_minutes=60, tagging_max_per_run=1
    )
    provider = _stub_tagging(monkeypatch, cfg, '{"tags": ["甲"], "entities": []}')

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    first = await pipe.run_once()
    assert first.enriched == 1
    assert len(provider.calls) == 1

    # 第二轮：被间隔挡住，一篇都不抽
    second = await pipe.run_once()
    assert second.enriched == 0
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_tagging_zero_interval_runs_every_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """间隔填 0 表示不节流，按每轮上限一直补。"""
    await login_admin(client)
    seed_articles(client, ["甲文", "乙文"])
    cfg = await enable_ai(
        client, embedding=MODEL, tagging=True, tagging_interval_minutes=0, tagging_max_per_run=1
    )
    provider = _stub_tagging(monkeypatch, cfg, '{"tags": ["乙"], "entities": []}')

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    await pipe.run_once()
    await pipe.run_once()

    assert len(provider.calls) == 2
    assert await enrich.count_pending(db_of(client)) == 0


@pytest.mark.asyncio
async def test_tagging_max_per_run_caps_the_batch(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一轮只该抽 `tagging_max_per_run` 篇，剩下的留给下一轮。"""
    await login_admin(client)
    seed_articles(client, [f"文章 {i}" for i in range(6)])
    cfg = await enable_ai(
        client, embedding=MODEL, tagging=True, tagging_interval_minutes=0, tagging_max_per_run=2
    )
    provider = _stub_tagging(monkeypatch, cfg, '{"tags": ["丙"], "entities": []}')

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert result.enriched == 2
    assert len(provider.calls) == 2
    assert await enrich.count_pending(db_of(client)) == 4


@pytest.mark.asyncio
async def test_tagging_daily_limit_stops_the_batch(client: httpx.AsyncClient) -> None:
    """已达每日上限时直接返回原因，决不能再调模型。"""
    await login_admin(client)
    seed_articles(client, [f"文章 {i}" for i in range(3)])
    cfg = await enable_ai(client, tagging=True, tagging_daily_limit=2)

    class CountingService:
        calls = 0

        async def run(self, **kwargs: Any) -> Any:
            CountingService.calls += 1
            raise AssertionError("已达上限时不该调用模型")

    # 先手工把两篇标成今天已抽过
    db = db_of(client)
    now = clock_of(client).now()
    for article_id in (1, 2):
        await enrich.save_extraction(
            db,
            article_id=article_id,
            extraction=enrich.Extraction(tags=[], entities=[]),
            now=now,
        )

    result = await enrich.enrich_pending(
        db, config=cfg, service=CountingService(), now=now, limit=10
    )

    assert result.processed == 0
    assert "每日上限" in result.reason
    assert CountingService.calls == 0


@pytest.mark.asyncio
async def test_tagging_daily_limit_shortens_the_batch(client: httpx.AsyncClient) -> None:
    """离上限只剩一篇时，这一轮就只抽一篇。"""
    await login_admin(client)
    seed_articles(client, [f"文章 {i}" for i in range(5)])
    cfg = await enable_ai(client, tagging=True, tagging_daily_limit=2)

    db = db_of(client)
    now = clock_of(client).now()
    await enrich.save_extraction(
        db, article_id=1, extraction=enrich.Extraction(tags=[], entities=[]), now=now
    )

    provider = FakeCompletionProvider('{"tags": ["丁"], "entities": []}')
    result = await enrich.enrich_pending(
        db,
        config=cfg,
        service=FakeService(cfg, provider),
        now=now,
        limit=10,
    )

    assert result.processed == 1
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_tagging_disabled_makes_no_calls(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关掉开关后管线连 service 都不该构造。"""
    await login_admin(client)
    seed_articles(client, ["一篇"])
    await enable_ai(client, embedding=MODEL, tagging=False)

    def fail_service_for(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("关闭标签后不该构造 AI 服务")

    monkeypatch.setattr(search_pipeline, "service_for", fail_service_for)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )

    pipe = search_pipeline.Pipeline(db_of(client), box_of(client), clock=clock_of(client))
    result = await pipe.run_once()

    assert result.enriched == 0


@pytest.mark.asyncio
async def test_ai_config_roundtrips_tagging_limits(client: httpx.AsyncClient) -> None:
    """三项限速必须能存进库、读回来，前端才有值可显示。"""
    await login_admin(client)
    response = await client.put(
        "/api/admin/ai/config",
        json={
            "tagging_enabled": True,
            "tagging_interval_minutes": 15,
            "tagging_max_per_run": 5,
            "tagging_daily_limit": 120,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tagging_interval_minutes"] == 15
    assert body["tagging_max_per_run"] == 5
    assert body["tagging_daily_limit"] == 120

    again = (await client.get("/api/admin/ai/config")).json()
    assert again["tagging_interval_minutes"] == 15
    assert again["tagging_daily_limit"] == 120


@pytest.mark.asyncio
async def test_config_response_reports_pending_count(client: httpx.AsyncClient) -> None:
    """设置页要能显示积压，`tagging_pending` 得是真数。"""
    await login_admin(client)
    seed_articles(client, ["甲", "乙", "丙"])

    body = (await client.get("/api/admin/ai/config")).json()
    assert body["tagging_pending"] == 3


@pytest.mark.asyncio
async def test_default_tagging_limits_are_conservative(client: httpx.AsyncClient) -> None:
    """默认值必须是限速的：每天几千篇全打标签是这次要解决的问题。"""
    await login_admin(client)
    body = (await client.get("/api/admin/ai/config")).json()
    assert body["tagging_interval_minutes"] == ai_config.DEFAULT_TAGGING_INTERVAL_MINUTES
    assert body["tagging_max_per_run"] == ai_config.DEFAULT_TAGGING_MAX_PER_RUN
    assert body["tagging_daily_limit"] == 0


# ---- 标签筛选 ----


@pytest.mark.asyncio
async def test_articles_can_be_filtered_by_tag(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["带标签的", "没标签的"])
    await enrich.save_extraction(
        db_of(client),
        article_id=ids[0],
        extraction=enrich.Extraction(tags=["数据库"], entities=[]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    response = await client.get("/api/articles", params={"tag": "数据库"})
    assert response.status_code == 200
    assert [item["title"] for item in response.json()["articles"]] == ["带标签的"]

    # 不传 tag 时两条都在
    response = await client.get("/api/articles")
    assert len(response.json()["articles"]) == 2


@pytest.mark.asyncio
async def test_tag_filter_respects_visibility(client: httpx.AsyncClient) -> None:
    """标签筛选必须与可见性叠加，不能成为绕过权限的入口。"""
    await login_admin(client)
    ids = seed_articles(client, ["管理员看的"])
    db = db_of(client)
    await enrich.save_extraction(
        db,
        article_id=ids[0],
        extraction=enrich.Extraction(tags=["机密"], entities=[]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    db.write_conn.execute("UPDATE feeds SET visibility = 'private', owner_id = 1")
    db.write_conn.commit()

    await client.post("/api/auth/logout")
    response = await client.post(
        "/api/auth/register", json={"email": "other@example.com", "password": STRONG}
    )
    assert response.status_code == 201

    response = await client.get("/api/articles", params={"tag": "机密"})
    assert response.status_code == 200
    assert response.json()["articles"] == []


@pytest.mark.asyncio
async def test_tag_filter_returns_empty_for_unknown_tag(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    seed_articles(client, ["普通文章"])
    response = await client.get("/api/articles", params={"tag": "不存在的标签"})
    assert response.status_code == 200
    assert response.json()["articles"] == []


@pytest.mark.asyncio
async def test_article_list_carries_tags(client: httpx.AsyncClient) -> None:
    """列表要带标签，前端才能"点文章上的标签去筛选"。"""
    await login_admin(client)
    ids = seed_articles(client, ["带标签的"])
    await enrich.save_extraction(
        db_of(client),
        article_id=ids[0],
        extraction=enrich.Extraction(tags=["数据库", "存储"], entities=[]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    listed = (await client.get("/api/articles")).json()["articles"]
    assert listed[0]["tags"] == ["存储", "数据库"]

    detail = (await client.get(f"/api/articles/{ids[0]}")).json()
    assert detail["tags"] == ["存储", "数据库"]


@pytest.mark.asyncio
async def test_tag_filter_combines_with_unread_filter(client: httpx.AsyncClient) -> None:
    """标签与未读是叠加关系，不是二选一。"""
    await login_admin(client)
    ids = seed_articles(client, ["已读带标签", "未读带标签"])
    db = db_of(client)
    for article_id in ids:
        await enrich.save_extraction(
            db,
            article_id=article_id,
            extraction=enrich.Extraction(tags=["共同"], entities=[]),
            now=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
    db.write_conn.execute(
        "INSERT INTO user_article_state (user_id, article_id, is_read, updated_at)"
        " VALUES (1, ?, 1, '2026-01-01T00:00:00.000000Z')",
        (ids[0],),
    )
    db.write_conn.commit()

    response = await client.get("/api/articles", params={"tag": "共同", "filter": "unread"})
    assert response.status_code == 200
    assert [item["title"] for item in response.json()["articles"]] == ["未读带标签"]


# ---- 实体 ----


async def seed_entities(client: httpx.AsyncClient, article_id: int, names: list[str]) -> list[int]:
    """一次写入多个实体。

    不能分两次调用 `save_extraction`——它会先删掉这篇文章的全部实体关联，
    第二次调用会把第一次建的连接冲掉。
    """
    await enrich.save_extraction(
        db_of(client),
        article_id=article_id,
        extraction=enrich.Extraction(tags=[], entities=[(name, "product") for name in names]),
        now=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    db = db_of(client)
    ids: list[int] = []
    for name in names:
        row = db.write_conn.execute(
            "SELECT id FROM entities WHERE name_lower = ?", (name.lower(),)
        ).fetchone()
        ids.append(int(row["id"]))
    return ids


@pytest.mark.asyncio
async def test_entity_list_and_ignore(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["提到 SQLite 的文章"])
    [entity_id] = await seed_entities(client, ids[0], ["SQLite"])

    response = await client.get("/api/search/entities")
    assert response.status_code == 200
    entities = response.json()
    assert [item["name"] for item in entities] == ["SQLite"]
    assert entities[0]["ignored"] is False
    assert entities[0]["article_count"] == 1

    response = await client.put(f"/api/search/entities/{entity_id}", json={"ignored": True})
    assert response.status_code == 200
    assert response.json()["ignored"] is True

    # 默认列表里不再出现
    assert (await client.get("/api/search/entities")).json() == []
    # 显式带上 include_ignored 才能看到
    response = await client.get("/api/search/entities", params={"include_ignored": True})
    assert [item["name"] for item in response.json()] == ["SQLite"]


@pytest.mark.asyncio
async def test_ignoring_entity_keeps_article_links(client: httpx.AsyncClient) -> None:
    """忽略只是标记，历史关联不能删——否则取消忽略后时间线恢复不了。"""
    await login_admin(client)
    ids = seed_articles(client, ["提到 SQLite 的文章"])
    [entity_id] = await seed_entities(client, ids[0], ["SQLite"])

    await client.put(f"/api/search/entities/{entity_id}", json={"ignored": True})
    await client.put(f"/api/search/entities/{entity_id}", json={"ignored": False})

    response = await client.get(f"/api/search/entities/{entity_id}/timeline")
    assert response.status_code == 200
    assert [item["article_id"] for item in response.json()] == [ids[0]]


@pytest.mark.asyncio
async def test_ignore_unknown_entity_is_404(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.put("/api/search/entities/99999", json={"ignored": True})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_member_cannot_merge_entities(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["一篇文章"])
    source_id, target_id = await seed_entities(client, ids[0], ["SQLite", "SQLite3"])

    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )

    response = await client.post(
        "/api/search/entities/merge", json={"source_id": source_id, "target_id": target_id}
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_merge_entities(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["一篇文章"])
    source_id, target_id = await seed_entities(client, ids[0], ["SQLite", "SQLite3"])

    response = await client.post(
        "/api/search/entities/merge", json={"source_id": source_id, "target_id": target_id}
    )
    assert response.status_code == 200
    assert response.json()["moved"] == 1

    # 被合并的实体不再出现在列表里，只剩保留方
    response = await client.get("/api/search/entities")
    assert [item["name"] for item in response.json()] == ["SQLite3"]

    # 软合并：源实体仍在表里，只是指向保留方
    row = db_of(client).write_conn.execute(
        "SELECT merged_into FROM entities WHERE id = ?", (source_id,)
    ).fetchone()
    assert int(row["merged_into"]) == target_id


@pytest.mark.asyncio
async def test_merge_entity_to_itself_is_400(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["一篇文章"])
    [entity_id] = await seed_entities(client, ids[0], ["SQLite"])

    response = await client.post(
        "/api/search/entities/merge",
        json={"source_id": entity_id, "target_id": entity_id},
    )
    assert response.status_code == 400


# ---- 标题翻译 ----


@pytest.mark.asyncio
async def test_translate_pending_fills_titles(client: httpx.AsyncClient) -> None:
    """英文标题在目标语言为中文时翻译，中文标题直接标记为已处理。"""
    await login_admin(client)
    ids = seed_articles(client, ["How SQLite Handles WAL", "中文标题不用翻"])
    cfg = await enable_ai(client, auto_translate=True, target_language="简体中文")

    service = FakeService(cfg, FakeCompletionProvider("SQLite 如何处理 WAL"))
    result = await ai_titles.translate_pending(
        db_of(client), service=service, lang="简体中文", limit=10
    )

    assert result.translated == 1
    assert result.skipped == 1
    rows = db_of(client).write_conn.execute(
        "SELECT id, title_translated FROM articles ORDER BY id"
    ).fetchall()
    by_id = {int(row["id"]): row["title_translated"] for row in rows}
    assert by_id[ids[0]] == "SQLite 如何处理 WAL"
    assert by_id[ids[1]] == "中文标题不用翻"


@pytest.mark.asyncio
async def test_translation_shows_up_in_article_list(client: httpx.AsyncClient) -> None:
    """列表接口要把 title_translated 带给前端，否则翻了也没人看。"""
    await login_admin(client)
    ids = seed_articles(client, ["How SQLite Handles WAL"])
    cfg = await enable_ai(client, auto_translate=True, target_language="简体中文")

    service = FakeService(cfg, FakeCompletionProvider("SQLite 如何处理 WAL"))
    await ai_titles.translate_pending(db_of(client), service=service, lang="简体中文", limit=10)

    response = await client.get("/api/articles")
    item = next(i for i in response.json()["articles"] if i["id"] == ids[0])
    assert item["title"] == "How SQLite Handles WAL"
    assert item["title_translated"] == "SQLite 如何处理 WAL"


@pytest.mark.asyncio
async def test_translation_resets_when_language_changes(client: httpx.AsyncClient) -> None:
    """换目标语言后旧译文必须清空，否则列表会混着两种语言。"""
    await login_admin(client)
    seed_articles(client, ["How SQLite Handles WAL"])
    await enable_ai(client, auto_translate=True, target_language="简体中文")

    db = db_of(client)
    db.write_conn.execute("UPDATE articles SET title_translated = '旧译文'")
    db.write_conn.commit()

    response = await client.put("/api/admin/ai/config", json={"target_language": "English"})
    assert response.status_code == 200
    row = db.write_conn.execute("SELECT title_translated FROM articles").fetchone()
    assert row["title_translated"] is None


# ---- 换模型与重建 ----


def write_vector(client: httpx.AsyncClient, article_id: int, model: str) -> None:
    db = db_of(client)
    blob, dim = vectors.to_blob(unit(1, 0, 0))
    db.write_conn.execute(
        "INSERT INTO article_vectors (article_id, embedding, dim, embedding_model, created_at)"
        " VALUES (?, ?, ?, ?, '2026-01-01T00:00:00.000000Z')"
        " ON CONFLICT(article_id) DO UPDATE SET embedding = excluded.embedding,"
        " dim = excluded.dim, embedding_model = excluded.embedding_model",
        (article_id, blob, dim, model),
    )
    db.write_conn.commit()


@pytest.mark.asyncio
async def test_changing_embedding_model_invalidates_vectors(client: httpx.AsyncClient) -> None:
    """换模型后旧向量必须清掉：维度与语义空间都变了，留着只会算出噪声。"""
    await login_admin(client)
    ids = seed_articles(client, ["数据库并发写入"])
    await enable_ai(client, embedding=MODEL)
    write_vector(client, ids[0], MODEL)
    assert await vectors.count_vectors(db_of(client), model=MODEL) == 1

    response = await client.put(
        "/api/admin/ai/config",
        json={"models": {"default": "gpt-4o-mini", "embedding": NEW_MODEL}},
    )
    assert response.status_code == 200

    assert await vectors.count_vectors(db_of(client), model=MODEL) == 0
    assert await vectors.count_missing(db_of(client), model=NEW_MODEL) == len(ids)


@pytest.mark.asyncio
async def test_same_model_keeps_vectors(client: httpx.AsyncClient) -> None:
    """只是改预算之类不该把索引全清——重建整库是很贵的。"""
    await login_admin(client)
    ids = seed_articles(client, ["数据库并发写入"])
    await enable_ai(client, embedding=MODEL)
    write_vector(client, ids[0], MODEL)

    await client.put("/api/admin/ai/config", json={"monthly_budget_micros": 50_000_000})

    assert await vectors.count_vectors(db_of(client), model=MODEL) == 1


@pytest.mark.asyncio
async def test_reindex_reports_reason_without_embedding_model(client: httpx.AsyncClient) -> None:
    """没有可用向量服务时，重建接口要说明原因而不是静默返回 0。"""
    await login_admin(client)
    seed_articles(client, ["一篇文章"])

    response = await client.post("/api/admin/ai/reindex")
    assert response.status_code == 200
    body = response.json()
    assert body["embedded"] == 0
    assert body["reason"] == "未配置向量模型，无法重建索引"


@pytest.mark.asyncio
async def test_reindex_embeds_missing_articles(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_admin(client)
    ids = seed_articles(client, ["数据库并发写入", "前端构建优化"])
    await enable_ai(client, embedding=MODEL)
    monkeypatch.setattr(
        ai_config, "build_provider", lambda cfg, *, feature, client=None: FakeEmbeddingProvider()
    )

    response = await client.post("/api/admin/ai/reindex")
    assert response.status_code == 200
    body = response.json()
    assert body["embedded"] == len(ids)
    assert body["pending"] == 0


@pytest.mark.asyncio
async def test_reindex_is_admin_only(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )
    assert (await client.post("/api/admin/ai/reindex")).status_code == 403


# ---- 上游故障时的短路 ----


@pytest.mark.asyncio
async def test_enrich_stops_after_consecutive_failures(client: httpx.AsyncClient) -> None:
    """上游连不上时不该把整批都试一遍——每篇都会等一个超时。"""
    await login_admin(client)
    seed_articles(client, [f"文章 {i}" for i in range(10)])
    cfg = await enable_ai(client, tagging=True)

    class BoomService:
        calls = 0

        async def run(self, **kwargs: Any) -> Any:
            BoomService.calls += 1
            raise ProviderError("无法连接 AI 服务：All connection attempts failed")

    result = await enrich.enrich_pending(
        db_of(client),
        config=cfg,
        service=BoomService(),
        now=clock_of(client).now(),
        limit=10,
    )

    assert result.processed == 0
    assert result.failed == enrich.ENRICH_MAX_CONSECUTIVE_FAILURES
    assert BoomService.calls == enrich.ENRICH_MAX_CONSECUTIVE_FAILURES


@pytest.mark.asyncio
async def test_translate_stops_after_consecutive_failures(client: httpx.AsyncClient) -> None:
    """标题翻译同理：连续三次失败就收工，不把剩下的一次性烧完。"""
    await login_admin(client)
    seed_articles(client, [f"English Title {i}" for i in range(10)])
    cfg = await enable_ai(client, auto_translate=True, target_language="简体中文")

    class BoomService:
        calls = 0
        config = cfg

        @property
        def configured(self) -> bool:
            return True

        async def run(self, **kwargs: Any) -> Any:
            BoomService.calls += 1
            raise ProviderError("无法连接 AI 服务：All connection attempts failed")

    result = await ai_titles.translate_pending(
        db_of(client), service=BoomService(), lang="简体中文", limit=10
    )

    assert result.translated == 0
    assert result.failed == ai_titles.TITLE_MAX_CONSECUTIVE_FAILURES
    assert BoomService.calls == ai_titles.TITLE_MAX_CONSECUTIVE_FAILURES


@pytest.mark.asyncio
async def test_provider_error_is_an_ai_error() -> None:
    """`ProviderError` 必须挂在 `AiError` 之下。

    否则上层的 `except AiError` 抓不到上游故障，只能落到 `except Exception`
    打整段 traceback——上游掉线是可预期的降级场景，不该按代码缺陷报。
    """
    from airss.ai.service import AiError
    from airss.ai.usage import BudgetExceeded

    assert issubclass(ProviderError, AiError)
    assert issubclass(BudgetExceeded, AiError)
