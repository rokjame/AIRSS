"""缓存与预算。核心断言是"同样的输入只打一次上游"。"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from airss.ai import cache as ai_cache
from airss.ai import usage as ai_usage
from airss.ai.config import AiConfig, ModelSettings
from airss.ai.crypto import SecretBox
from airss.ai.prompts import SUMMARY_SHORT, TRANSLATE
from airss.ai.service import AiNotConfigured, AiService
from airss.ai.types import Usage
from airss.store import Database, FrozenClock
from tests.fake_upstream import FakeUpstream, error_response, openai_completion


@pytest.fixture
def box(tmp_path: Path) -> SecretBox:
    return SecretBox(tmp_path / "secret.key")


def configured(**overrides: object) -> AiConfig:
    base = AiConfig(
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        models=ModelSettings(default="gpt-4o-mini", embedding="text-embedding-3-small"),
    )
    return base.with_updates(dict(overrides)) if overrides else base


def make_service(
    db: Database, clock: FrozenClock, box: SecretBox, upstream: FakeUpstream, **overrides: object
) -> AiService:
    from airss.ai.openai_compatible import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        model="gpt-4o-mini",
        embedding_model="text-embedding-3-small",
        client=upstream.client,
    )
    return AiService(
        db,
        config=configured(**overrides),
        box=box,
        now=clock.now(),
        provider=provider,
    )


@pytest.mark.asyncio
async def test_same_input_hits_upstream_once(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("这是摘要"))
    service = make_service(db, clock, box, upstream)

    first = await service.run(
        feature="summary",
        prompt=SUMMARY_SHORT,
        values={"title": "标题", "body": "正文" * 50},
        cache_content="正文" * 50,
    )
    second = await service.run(
        feature="summary",
        prompt=SUMMARY_SHORT,
        values={"title": "标题", "body": "正文" * 50},
        cache_content="正文" * 50,
    )

    assert upstream.calls == 1
    assert first.cached is False
    assert second.cached is True
    assert second.text == "这是摘要"


@pytest.mark.asyncio
async def test_different_content_misses_cache(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("摘要"))
    service = make_service(db, clock, box, upstream)

    await service.run(
        feature="summary", prompt=SUMMARY_SHORT,
        values={"title": "A", "body": "内容一"}, cache_content="内容一",
    )
    await service.run(
        feature="summary", prompt=SUMMARY_SHORT,
        values={"title": "A", "body": "内容二"}, cache_content="内容二",
    )
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_cache_key_includes_prompt_version(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    """改了提示词但没升版本号 → 命中旧缓存；升了版本 → 重新生成。"""
    from dataclasses import replace

    upstream = FakeUpstream(lambda r: openai_completion("摘要"))
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "b"}

    await service.run(
        feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b"
    )
    bumped = replace(SUMMARY_SHORT, version="summary-short-v2")
    await service.run(feature="summary", prompt=bumped, values=values, cache_content="b")

    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_cache_key_includes_model(db: Database, clock: FrozenClock, box: SecretBox) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("摘要"))
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "b"}

    await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")

    other = AiService(
        db,
        config=AiConfig(
            base_url="https://api.example.com/v1",
            models=ModelSettings(default="gpt-4.1-mini"),
        ),
        box=box,
        now=clock.now(),
        provider=service._provider,
    )
    await other.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_translation_cache_separates_language(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("译文"))
    service = make_service(db, clock, box, upstream)
    values = {"lang": "简体中文", "body": "hello world"}

    await service.run(feature="translate", prompt=TRANSLATE, values=values, cache_content="hello world")

    english = AiService(
        db,
        config=configured(target_language="English"),
        box=box,
        now=clock.now(),
        provider=service._provider,
    )
    await english.run(
        feature="translate", prompt=TRANSLATE,
        values={"lang": "English", "body": "hello world"}, cache_content="hello world",
    )
    # 同一段原文翻成不同语言不能共用缓存
    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_no_cache_content_means_no_cache_write(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("回答"))
    service = make_service(db, clock, box, upstream)

    for _ in range(2):
        await service.run(
            feature="chat", prompt=SUMMARY_SHORT,
            values={"title": "t", "body": "b"}, cache_content=None,
        )

    assert upstream.calls == 2
    row = await db.fetch_one("SELECT COUNT(*) AS n FROM ai_cache WHERE feature = 'chat'")
    assert int(row["n"]) == 0


@pytest.mark.asyncio
async def test_expired_entry_is_ignored(db: Database, clock: FrozenClock, box: SecretBox) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("摘要"))
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "b"}

    await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")
    await db.execute("UPDATE ai_cache SET expires_at = ?", ("2000-01-01T00:00:00.000000Z",))
    await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")

    assert upstream.calls == 2


@pytest.mark.asyncio
async def test_corrupted_cache_row_is_ignored(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    key = ai_cache.cache_key(
        content_hash_value="x", feature="summary", model="m", prompt_version="v"
    )
    await db.execute(
        "INSERT INTO ai_cache (cache_key, feature, payload, created_at) VALUES (?, ?, ?, ?)",
        (key, "summary", "{broken", "2026-01-01T00:00:00.000000Z"),
    )
    assert await ai_cache.get(db, key, now=clock.now()) is None


@pytest.mark.asyncio
async def test_usage_is_recorded(db: Database, clock: FrozenClock, box: SecretBox) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("摘要", in_tokens=1000, out_tokens=200))
    service = make_service(db, clock, box, upstream)

    await service.run(
        feature="summary", prompt=SUMMARY_SHORT,
        values={"title": "t", "body": "b"}, cache_content="b",
    )

    row = await db.fetch_one(
        "SELECT feature, model, input_tokens, output_tokens, cost_micros FROM ai_usage"
    )
    assert row is not None
    assert row["feature"] == "summary"
    assert row["input_tokens"] == 1000
    assert row["output_tokens"] == 200
    assert int(row["cost_micros"]) > 0


@pytest.mark.asyncio
async def test_cached_hit_records_no_usage(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion("摘要"))
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "b"}

    await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")
    await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")

    row = await db.fetch_one("SELECT COUNT(*) AS n FROM ai_usage")
    assert int(row["n"]) == 1


@pytest.mark.asyncio
async def test_not_configured_raises_readable_error(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    service = AiService(db, config=AiConfig(), box=box, now=clock.now())
    with pytest.raises(AiNotConfigured, match="还没有配置 AI"):
        await service.run(
            feature="summary", prompt=SUMMARY_SHORT,
            values={"title": "t", "body": "b"}, cache_content="b",
        )


@pytest.mark.asyncio
async def test_budget_blocks_calls(db: Database, clock: FrozenClock, box: SecretBox) -> None:
    upstream = FakeUpstream(lambda r: openai_completion())
    # 预算 $0.000001，一次调用就超
    service = make_service(db, clock, box, upstream, monthly_budget_micros=1)

    await ai_usage.record(
        db,
        feature="summary",
        model="gpt-4o-mini",
        usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000),
        now=clock.now(),
    )

    with pytest.raises(ai_usage.BudgetExceeded) as exc_info:
        await service.run(
            feature="summary", prompt=SUMMARY_SHORT,
            values={"title": "t", "body": "b"}, cache_content="b",
        )
    assert "上限" in str(exc_info.value)
    assert upstream.calls == 0


@pytest.mark.asyncio
async def test_zero_budget_means_unlimited(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    upstream = FakeUpstream(lambda r: openai_completion())
    service = make_service(db, clock, box, upstream, monthly_budget_micros=0)
    await ai_usage.record(
        db, feature="summary", model="m",
        usage=Usage(10_000_000, 10_000_000), now=clock.now(),
    )

    result = await service.run(
        feature="summary", prompt=SUMMARY_SHORT,
        values={"title": "t", "body": "b"}, cache_content="b",
    )
    assert result.text


@pytest.mark.asyncio
async def test_budget_resets_next_month(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    """上月的花费不该吃掉这月的额度。"""
    upstream = FakeUpstream(lambda r: openai_completion())
    service = make_service(db, clock, box, upstream, monthly_budget_micros=1_000)

    last_month = (clock.now().replace(day=1) - timedelta(days=1))
    await ai_usage.record(
        db, feature="summary", model="gpt-4o-mini",
        usage=Usage(10_000_000, 10_000_000), now=last_month,
    )
    assert await ai_usage.month_spent(db, now=clock.now()) == 0

    await service.run(
        feature="summary", prompt=SUMMARY_SHORT,
        values={"title": "t", "body": "b"}, cache_content="b",
    )
    assert upstream.calls == 1


@pytest.mark.asyncio
async def test_upstream_failure_is_not_cached(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    """失败不写缓存，否则一次超时会让这篇文永远拿不到摘要。"""
    calls = {"n": 0}

    def handler(request: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            return error_response(500, "boom")
        return openai_completion("成功了")

    upstream = FakeUpstream(handler)  # type: ignore[arg-type]
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "b"}

    from airss.ai.types import ProviderError

    with pytest.raises(ProviderError):
        await service.run(feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b")

    result = await service.run(
        feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="b"
    )
    assert result.text == "成功了"


@pytest.mark.asyncio
async def test_empty_completion_is_not_cached(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    """空返回不能进缓存。

    推理模型把 max_tokens 花在思考上时，正文会被截成空串。缓存它等于
    给这篇文钉死一个永久空摘要——用户换模型重新生成也会被"命中缓存"挡住。
    """
    upstream = FakeUpstream(lambda r: openai_completion(""))
    service = make_service(db, clock, box, upstream)
    values = {"title": "t", "body": "正文" * 40}

    from airss.ai.types import ProviderError

    with pytest.raises(ProviderError):
        await service.run(
            feature="summary", prompt=SUMMARY_SHORT, values=values, cache_content="正文" * 40
        )

    rows = await db.fetch_all("SELECT cache_key FROM ai_cache WHERE feature = 'summary'")
    assert rows == []


@pytest.mark.asyncio
async def test_empty_stream_raises_instead_of_finishing_silently(
    db: Database, clock: FrozenClock, box: SecretBox
) -> None:
    """流式一个字都没吐出来时，要报错而不是安静结束。

    安静结束会让前端把空串当成功，界面上只剩一片空白，用户不知道发生了什么。
    """
    from tests.fake_upstream import openai_stream

    upstream = FakeUpstream(lambda r: openai_stream([]))
    service = make_service(db, clock, box, upstream)

    from airss.ai.types import ProviderError

    with pytest.raises(ProviderError):
        async for _ in service.stream(
            feature="summary",
            prompt=SUMMARY_SHORT,
            values={"title": "t", "body": "正文" * 40},
        ):
            pass


@pytest.mark.asyncio
async def test_purge_expired_only_removes_expired(
    db: Database, clock: FrozenClock
) -> None:
    await ai_cache.put(db, "old", feature="summary", payload={"text": "a"}, now=clock.now())
    await ai_cache.put(db, "keep", feature="summary", payload={"text": "b"}, now=clock.now(), ttl_days=0)
    await db.execute("UPDATE ai_cache SET expires_at = ? WHERE cache_key = 'old'", ("2000-01-01T00:00:00.000000Z",))

    removed = await ai_cache.purge_expired(db, now=clock.now())
    assert removed == 1
    assert await ai_cache.get(db, "keep", now=clock.now()) is not None


def test_price_table_prefers_longer_prefix() -> None:
    """gpt-4o 会抢走 gpt-4o-mini 的价。必须长前缀优先。"""
    mini = ai_usage.price_of("gpt-4o-mini-2024-07-18")
    full = ai_usage.price_of("gpt-4o-2024-08-06")
    assert mini != full
    assert mini[0] < full[0]


def test_unknown_model_uses_fallback_price() -> None:
    assert ai_usage.price_of("some-unknown-model") == ai_usage.UNKNOWN_PRICE


def test_estimate_cost_math() -> None:
    # gpt-4o-mini: 输入 0.15/M，输出 0.6/M
    cost = ai_usage.estimate_cost_micros(
        "gpt-4o-mini", Usage(input_tokens=1_000_000, output_tokens=1_000_000)
    )
    assert cost == 150_000 + 600_000
