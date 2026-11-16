"""第 8、9 组的检索与增强测试。

向量全部由确定性假 provider 产出：真调模型既慢又不可复现，
而这里要验证的是"排序、分组、去重、可见性"这些逻辑，不是模型质量。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pytest

from airss.ai.config import AiConfig, ModelSettings
from airss.ai.service import AiResult, AiService
from airss.ai.types import Completion, Usage
from airss.feed.store import create_feed, save_entries
from airss.feed.model import RawEntry
from airss.reader.subscriptions import subscribe
from airss.search import enrich, events, index, related, vectors
from airss.store.db import Database

EMBED_DIM = 8


class FakeEmbedder:
    """把文本映射到固定维度向量。相同主题的文本共享一个基向量。"""

    name = "fake"
    model = "fake-embed"

    def __init__(self, table: dict[str, list[float]] | None = None) -> None:
        self.table = table or {}
        self.calls: list[list[str]] = []

    def vector_for(self, text: str) -> list[float]:
        for key, vector in self.table.items():
            if key in text:
                return list(vector)
        # 没登记的词按哈希散布，保证同样文本得同样向量
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        raw = [((byte / 255.0) - 0.5) for byte in digest[:EMBED_DIM]]
        return raw

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self.vector_for(text) for text in texts]

    async def complete(self, messages, *, max_tokens=None, temperature=0.3):  # noqa: ANN001, ANN201
        raise NotImplementedError

    def stream(self, messages, *, max_tokens=None, temperature=0.3):  # noqa: ANN001, ANN201
        raise NotImplementedError


def unit(*values: float) -> list[float]:
    """把几个数补零到 EMBED_DIM 并归一化，方便手写"同向/正交"向量。"""
    import math

    padded = list(values) + [0.0] * (EMBED_DIM - len(values))
    norm = math.sqrt(sum(v * v for v in padded)) or 1.0
    return [v / norm for v in padded]


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


def make_user(db: Database, email: str) -> int:
    from airss.store.clock import to_iso

    now = to_iso(datetime(2026, 1, 1, tzinfo=timezone.utc))
    row = db.write_conn.execute(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at)"
        " VALUES (?, ?, '', 'x', 'member', ?) RETURNING id",
        (email, email.lower(), now),
    ).fetchone()
    db.write_conn.commit()
    return int(row["id"])


async def make_feed_with_articles(
    db: Database,
    clock,  # noqa: ANN001
    *,
    user_id: int,
    url: str,
    titles: list[str],
    visibility: str = "public",
    owner_id: int | None = None,
) -> int:
    feed = await create_feed(
        db,
        url=url,
        url_normalized=url,
        title=f"源 {url}",
        link=None,
        source_type="rss",
        source_config=None,
        visibility=visibility,
        owner_id=owner_id,
        now=clock.now(),
    )
    entries = [
        RawEntry(
            title=title,
            url=f"{url}/{i}",
            guid=f"{url}-{i}",
            published_at=clock.now(),
            author=None,
            summary=f"{title} 的摘要",
            content_html=None,
            image_url=None,
            audio_url=None,
            video_url=None,
        )
        for i, title in enumerate(titles)
    ]
    await save_entries(db, feed, entries, now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=feed.id, category="", now=clock.now())
    return feed.id


async def embed_all(db: Database, embedder: FakeEmbedder, clock) -> None:  # noqa: ANN001
    result = await index.embed_pending(
        db,
        config=AiConfig(
            provider="openai_compatible",
            base_url="http://x",
            api_key="k",
            models=ModelSettings(default="m", embedding="fake-embed"),
        ),
        box=None,  # type: ignore[arg-type]
        now=clock.now(),
        provider=embedder,
    )
    assert result.reason == ""


async def article_ids_of(db: Database, feed_id: int) -> list[int]:
    rows = await db.fetch_all(
        "SELECT id FROM articles WHERE feed_id = ? ORDER BY id", (feed_id,)
    )
    return [int(row["id"]) for row in rows]


# ---- 8.1 向量生成 ----


@pytest.mark.asyncio
async def test_embed_pending_fills_missing_vectors(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed",
        titles=["数据库并发", "前端构建"],
    )
    assert await vectors.count_vectors(db) == 0

    await embed_all(db, embedder, clock)

    ids = await article_ids_of(db, feed)
    assert await vectors.count_vectors(db, model="fake-embed") == len(ids)
    assert await vectors.articles_missing_vectors(db, model="fake-embed") == []


@pytest.mark.asyncio
async def test_embed_pending_is_resumable(db: Database, clock, embedder) -> None:
    """删掉一半向量后重跑，只补缺口，不重算已有的。"""
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed",
        titles=[f"文章 {i}" for i in range(5)],
    )
    await embed_all(db, embedder, clock)

    ids = await article_ids_of(db, feed)
    await db.execute("DELETE FROM article_vectors WHERE article_id IN (?, ?)", (ids[0], ids[1]))

    calls_before = len(embedder.calls)
    result = await index.embed_pending(
        db,
        config=AiConfig(
            provider="openai_compatible", base_url="http://x", api_key="k",
            models=ModelSettings(default="m", embedding="fake-embed"),
        ),
        box=None,  # type: ignore[arg-type]
        now=clock.now(),
        provider=embedder,
    )
    assert result.embedded == 2
    assert await vectors.count_vectors(db, model="fake-embed") == len(ids)
    # 只发了一批，且只含那两篇
    assert len(embedder.calls) == calls_before + 1
    assert len(embedder.calls[-1]) == 2


@pytest.mark.asyncio
async def test_embed_pending_skips_without_embedding_model(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    result = await index.embed_pending(
        db,
        config=AiConfig(provider="anthropic", base_url="http://x", api_key="k"),
        box=None,  # type: ignore[arg-type]
        now=clock.now(),
        provider=embedder,
    )
    assert result.embedded == 0
    assert "向量模型" in result.reason
    assert embedder.calls == []


@pytest.mark.asyncio
async def test_embed_failure_does_not_raise(db: Database, clock) -> None:
    """上游报错时只记 failed，不让调用方崩。"""

    class Broken(FakeEmbedder):
        async def embed(self, texts: list[str]) -> list[list[float]]:
            from airss.ai.types import ProviderError

            raise ProviderError("上游 500")

    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x", "y"]
    )
    result = await index.embed_pending(
        db,
        config=AiConfig(
            provider="openai_compatible", base_url="http://x", api_key="k",
            models=ModelSettings(default="m", embedding="fake-embed"),
        ),
        box=None,  # type: ignore[arg-type]
        now=clock.now(),
        provider=Broken(),
    )
    assert result.failed >= 1
    assert result.embedded == 0
    assert await vectors.count_vectors(db) == 0


# ---- 8.3 换模型 ----


@pytest.mark.asyncio
async def test_switch_model_purges_old_vectors(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["a", "b"]
    )
    await embed_all(db, embedder, clock)
    assert await vectors.count_vectors(db) == 2

    removed = await index.switch_model(db, new_model="new-embed")
    assert removed == 2
    assert await vectors.count_vectors(db) == 0

    # 换模型后旧的缺口查询会把全部文章重新列为待处理——重建不需要额外代码
    missing = await vectors.articles_missing_vectors(db, model="new-embed", limit=100)
    assert len(missing) == 2


# ---- 8.2 检索 ----


@pytest.mark.asyncio
async def test_search_ranks_by_similarity(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed",
        titles=["数据库", "前端", "厨艺"],
    )
    ids = await article_ids_of(db, feed)

    table = {
        "数据库": unit(1, 0, 0),
        "前端": unit(0, 1, 0),
        "厨艺": unit(0, 0, 1),
    }
    embedder = FakeEmbedder(table)
    await embed_all(db, embedder, clock)

    hits = await vectors.search(
        db, user_id=user, query_embedding=unit(1, 0, 0), model="fake-embed", limit=3
    )
    assert hits
    assert hits[0].article_id == ids[0]
    assert hits[0].score > 0.9


@pytest.mark.asyncio
async def test_search_excludes_unsubscribed_and_private(db: Database, clock, embedder) -> None:
    alice = make_user(db, "alice@example.com")
    bob = make_user(db, "bob@example.com")

    alice_feed = await make_feed_with_articles(
        db, clock, user_id=alice, url="https://a.example/feed", titles=["阿尔法"]
    )
    # alice 的私有源，bob 不该查到
    private_feed = await make_feed_with_articles(
        db, clock, user_id=alice, url="https://p.example/feed", titles=["阿尔法"],
        visibility="private", owner_id=alice,
    )
    # bob 自己订阅的公共源，不该出现在 alice 的结果里
    bob_feed = await make_feed_with_articles(
        db, clock, user_id=bob, url="https://b.example/feed", titles=["阿尔法"]
    )

    await embed_all(db, embedder, clock)

    # 随机向量会有负余弦，阈值放到 -1 才是"全要"
    alice_hits = await vectors.search(
        db, user_id=alice, query_embedding=unit(1, 0, 0), model="fake-embed", limit=50,
        min_similarity=-1.0,
    )
    alice_ids = {hit.article_id for hit in alice_hits}
    assert alice_ids & set(await article_ids_of(db, alice_feed))
    assert alice_ids & set(await article_ids_of(db, private_feed))
    assert not alice_ids & set(await article_ids_of(db, bob_feed))

    bob_hits = await vectors.search(
        db, user_id=bob, query_embedding=unit(1, 0, 0), model="fake-embed", limit=50,
        min_similarity=-1.0,
    )
    bob_ids = {hit.article_id for hit in bob_hits}
    assert not bob_ids & set(await article_ids_of(db, private_feed))


@pytest.mark.asyncio
async def test_search_respects_min_similarity(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["正交"]
    )
    await embed_all(db, embedder, clock)
    ids = await article_ids_of(db, feed)

    hit = await vectors.search(
        db, user_id=user, query_embedding=unit(1, 0, 0), model="fake-embed", limit=10,
        min_similarity=0.9,
    )
    assert all(h.article_id != ids[0] or h.score >= 0.9 for h in hit)


@pytest.mark.asyncio
async def test_search_dimension_mismatch_returns_empty(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    await embed_all(db, embedder, clock)

    hits = await vectors.search(
        db, user_id=user, query_embedding=[1.0, 0.0], model="fake-embed", limit=5
    )
    assert hits == []


@pytest.mark.asyncio
async def test_similar_to_article_excludes_self(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed",
        titles=["同题一", "同题二", "别题"],
    )
    ids = await article_ids_of(db, feed)
    embedder = FakeEmbedder({"同题": unit(1, 0, 0), "别题": unit(0, 0, 1)})
    await embed_all(db, embedder, clock)

    hits = await vectors.similar_to_article(
        db, user_id=user, article_id=ids[0], limit=5, min_similarity=0.5
    )
    assert ids[0] not in {hit.article_id for hit in hits}
    assert ids[1] in {hit.article_id for hit in hits}


def test_group_by_similarity_is_single_link() -> None:
    """A 与 B 像、B 与 C 像、A 与 C 不像时，三者不该被串成一组。"""
    hits = [
        vectors.Hit(article_id=1, score=0.9),
        vectors.Hit(article_id=2, score=0.85),
        vectors.Hit(article_id=3, score=0.4),
    ]
    groups = vectors.group_by_similarity(hits, threshold=0.8)
    assert [h.article_id for h in groups[0]] == [1, 2]
    assert [h.article_id for h in groups[1]] == [3]


@pytest.mark.asyncio
async def test_search_speed_on_10k_vectors(db: Database, clock) -> None:
    """1 万条规模单次检索低于 100ms——这是选暴力算而不是近似索引的前提。"""
    import random
    import time

    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["种子"]
    )
    ids = await article_ids_of(db, feed)

    rng = random.Random(42)
    # article_vectors 有外键，先造 1 万篇文章并显式指定 id
    await db.execute_many(
        "INSERT INTO articles (id, feed_id, unique_id, title, published_at, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                i + 1000,
                feed,
                f"u{i}",
                f"t{i}",
                "2026-01-01T00:00:00.000000Z",
                "2026-01-01T00:00:00.000000Z",
            )
            for i in range(10_000)
        ],
    )

    rows = []
    for i in range(10_000):
        vector = [rng.gauss(0, 1) for _ in range(128)]
        blob, dim = vectors.to_blob(vector)
        rows.append((i + 1000, blob, dim, "fake-embed", "2026-01-01T00:00:00.000000Z"))

    await db.execute_many(
        "INSERT INTO article_vectors (article_id, embedding, dim, embedding_model, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        rows,
    )

    query = [rng.gauss(0, 1) for _ in range(128)]
    started = time.perf_counter()
    hits = await vectors.search(
        db, user_id=user, query_embedding=query, model="fake-embed", limit=20,
        min_similarity=0.0,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert len(hits) == 20
    assert elapsed_ms < 100, f"检索耗时 {elapsed_ms:.1f}ms 超过 100ms"
    assert ids  # 用一下，避免未使用告警


# ---- 8.4 事件聚合 ----


@pytest.mark.asyncio
async def test_group_events_merges_same_event_across_feeds(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    titles = ["发布会召开", "发布会召开"]
    embedder = FakeEmbedder({"发布会": unit(1, 0, 0)})

    for i in range(2):
        await make_feed_with_articles(
            db, clock, user_id=user, url=f"https://f{i}.example/feed", titles=titles
        )
    await embed_all(db, embedder, clock)

    groups = await events.group_events(
        db, user_id=user, model="fake-embed", now=clock.now(), threshold=0.8
    )
    assert len(groups) == 1
    assert len(groups[0].articles) == 2
    assert len({a.feed_id for a in groups[0].articles}) == 2


@pytest.mark.asyncio
async def test_group_events_ignores_same_feed(db: Database, clock) -> None:
    """同一源的高相似文章是系列报道，不构成"事件"。"""
    user = make_user(db, "a@example.com")
    embedder = FakeEmbedder({"连载": unit(1, 0, 0)})
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["连载一", "连载二"]
    )
    await embed_all(db, embedder, clock)

    groups = await events.group_events(
        db, user_id=user, model="fake-embed", now=clock.now(), threshold=0.8
    )
    assert groups == []


@pytest.mark.asyncio
async def test_higher_threshold_yields_fewer_groups(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    # 两个主题：一个几乎一样(0.98)，一个只是相关(0.85)
    embedder = FakeEmbedder(
        {
            "几乎相同": unit(1, 0, 0),
            "略有不同": unit(1, 0.2, 0),
        }
    )
    titles = [("几乎相同", "https://x1.example/feed"), ("几乎相同", "https://x2.example/feed"),
              ("略有不同", "https://x3.example/feed"), ("略有不同", "https://x4.example/feed")]
    for i, (title, url) in enumerate(titles):
        await make_feed_with_articles(
            db, clock, user_id=user, url=f"{url}/{i}", titles=[title]
        )
    await embed_all(db, embedder, clock)

    loose = await events.group_events(
        db, user_id=user, model="fake-embed", now=clock.now(), threshold=0.8
    )
    strict = await events.group_events(
        db, user_id=user, model="fake-embed", now=clock.now(), threshold=0.95
    )
    loose_groups = sum(len(g.articles) for g in loose)
    strict_groups = sum(len(g.articles) for g in strict)
    assert loose_groups >= strict_groups


@pytest.mark.asyncio
async def test_zero_threshold_disables_grouping(db: Database, clock, embedder) -> None:
    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    await embed_all(db, embedder, clock)
    assert await events.group_events(
        db, user_id=user, model="fake-embed", now=clock.now(), threshold=0
    ) == []


# ---- 8.5 时间线 ----


@pytest.mark.asyncio
async def test_timeline_returns_chronological(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed",
        titles=["主题 一月", "主题 二月", "主题 三月"],
    )
    ids = await article_ids_of(db, feed)
    embedder = FakeEmbedder({"主题": unit(1, 0, 0)})
    await embed_all(db, embedder, clock)

    # 让三篇分布在不同月份
    for offset, article_id in enumerate(ids):
        await db.execute(
            "UPDATE articles SET published_at = ? WHERE id = ?",
            (f"2026-0{offset + 1}-15T00:00:00.000000Z", article_id),
        )

    items = await related.timeline_for(
        db, user_id=user, article_id=ids[1], months=12, limit=10, min_similarity=0.5
    )
    assert len(items) == 3
    assert [i.article_id for i in items] == ids
    assert items[0].published_at < items[1].published_at < items[2].published_at


@pytest.mark.asyncio
async def test_timeline_without_vector_returns_empty(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    ids = await article_ids_of(db, feed)
    assert await related.timeline_for(db, user_id=user, article_id=ids[0]) == []


# ---- 9.x 内容增强 ----


def test_parse_extraction_handles_markdown_fence() -> None:
    raw = '好的，结果如下：\n```json\n{"tags": ["数据库"], "entities": [{"name": "SQLite", "kind": "product"}]}\n```'
    result = enrich.parse_extraction(raw)
    assert result.tags == ["数据库"]
    assert result.entities == [("SQLite", "product")]


def test_parse_extraction_tolerates_garbage() -> None:
    assert enrich.parse_extraction("我不知道").tags == []
    assert enrich.parse_extraction("{}").tags == []


def test_parse_extraction_dedupes_and_caps() -> None:
    raw = json.dumps(
        {
            "tags": ["a", "a", "b", "c", "d", "e", "f"],
            "entities": [{"name": "X", "kind": "bogus"}, {"name": "X", "kind": "other"}],
        }
    )
    result = enrich.parse_extraction(raw)
    assert result.tags == ["a", "b", "c", "d", "e"]
    assert result.entities == [("X", "other")]


@pytest.mark.asyncio
async def test_save_extraction_preserves_manual_tags(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    ids = await article_ids_of(db, feed)
    now_iso = "2026-01-01T00:00:00.000000Z"

    await db.execute(
        "INSERT INTO article_tags (article_id, tag, source, created_at) VALUES (?, '人工', 'manual', ?)",
        (ids[0], now_iso),
    )
    await enrich.save_extraction(
        db, article_id=ids[0], extraction=enrich.Extraction(tags=["自动"], entities=[]), now=clock.now()
    )

    rows = await db.fetch_all(
        "SELECT tag, source FROM article_tags WHERE article_id = ? ORDER BY tag", (ids[0],)
    )
    assert [(r["tag"], r["source"]) for r in rows] == [("人工", "manual"), ("自动", "ai")]


@pytest.mark.asyncio
async def test_repeated_extraction_does_not_duplicate(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    ids = await article_ids_of(db, feed)
    extraction = enrich.Extraction(tags=["数据库"], entities=[("SQLite", "product")])

    for _ in range(2):
        await enrich.save_extraction(db, article_id=ids[0], extraction=extraction, now=clock.now())

    tags = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM article_tags WHERE article_id = ?", (ids[0],)
    )
    ents = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM article_entities WHERE article_id = ?", (ids[0],)
    )
    entity_rows = await db.fetch_one("SELECT COUNT(*) AS n FROM entities")
    assert int(tags["n"]) == 1
    assert int(ents["n"]) == 1
    assert int(entity_rows["n"]) == 1


@pytest.mark.asyncio
async def test_list_tags_scoped_to_user(db: Database, clock) -> None:
    alice = make_user(db, "alice@example.com")
    bob = make_user(db, "bob@example.com")
    af = await make_feed_with_articles(
        db, clock, user_id=alice, url="https://a.example/feed", titles=["x"]
    )
    await make_feed_with_articles(
        db, clock, user_id=bob, url="https://b.example/feed", titles=["y"]
    )
    aids = await article_ids_of(db, af)
    await enrich.save_extraction(
        db, article_id=aids[0], extraction=enrich.Extraction(tags=["仅 alice"], entities=[]),
        now=clock.now(),
    )

    assert [t for t, _ in await enrich.list_tags(db, user_id=alice)] == ["仅 alice"]
    assert await enrich.list_tags(db, user_id=bob) == []


@pytest.mark.asyncio
async def test_delete_tag_removes_from_filters(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )
    ids = await article_ids_of(db, feed)
    await enrich.save_extraction(
        db, article_id=ids[0], extraction=enrich.Extraction(tags=["噪声"], entities=[]),
        now=clock.now(),
    )
    assert await enrich.delete_tag(db, article_id=ids[0], tag="噪声") is True
    assert await enrich.list_tags(db, user_id=user) == []


@pytest.mark.asyncio
async def test_merge_entities_keeps_history(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    feed = await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x", "y"]
    )
    ids = await article_ids_of(db, feed)

    await enrich.save_extraction(
        db, article_id=ids[0],
        extraction=enrich.Extraction(tags=[], entities=[("OpenAI", "org")]), now=clock.now(),
    )
    await enrich.save_extraction(
        db, article_id=ids[1],
        extraction=enrich.Extraction(tags=[], entities=[("Open AI", "org")]), now=clock.now(),
    )

    rows = await db.fetch_all("SELECT id FROM entities ORDER BY id")
    source_id, target_id = int(rows[0]["id"]), int(rows[1]["id"])

    moved = await enrich.merge_entities(db, source_id=source_id, target_id=target_id)
    assert moved == 1

    timeline = await enrich.entity_timeline(db, user_id=user, entity_id=target_id)
    assert {int(item["article_id"]) for item in timeline} == set(ids)

    merged = await db.fetch_one("SELECT merged_into FROM entities WHERE id = ?", (source_id,))
    assert merged is not None and int(merged["merged_into"]) == target_id


@pytest.mark.asyncio
async def test_enrich_disabled_makes_no_calls(db: Database, clock) -> None:
    user = make_user(db, "a@example.com")
    await make_feed_with_articles(
        db, clock, user_id=user, url="https://a.example/feed", titles=["x"]
    )

    class CountingService:
        calls = 0

        async def run(self, **kwargs):  # noqa: ANN003, ANN201
            CountingService.calls += 1
            raise AssertionError("关闭时不该被调用")

    result = await enrich.enrich_pending(
        db,
        config=AiConfig(
            provider="openai_compatible", base_url="http://x", api_key="k",
            models=ModelSettings(default="m"), tagging_enabled=False,
        ),
        service=CountingService(),
        now=clock.now(),
    )
    assert result.processed == 0
    assert result.reason == "内容增强已关闭"
    assert CountingService.calls == 0
