"""两个适配器必须收敛到同一组行为。"""

from __future__ import annotations

import json

import httpx
import pytest

from airss.ai.anthropic import AnthropicProvider
from airss.ai.openai_compatible import OpenAICompatibleProvider
from airss.ai.types import (
    MODELS_TIMEOUT,
    PROBE_TIMEOUT,
    Message,
    ProviderError,
    create_http_client,
    is_loopback_url,
    parse_model_names,
)
from tests.fake_upstream import (
    FakeUpstream,
    anthropic_completion,
    anthropic_stream,
    error_response,
    openai_completion,
    openai_stream,
)

MESSAGES = [
    Message(role="system", content="你是助手"),
    Message(role="user", content="总结这段"),
]


def openai_provider(handler) -> tuple[OpenAICompatibleProvider, FakeUpstream]:
    upstream = FakeUpstream(handler)
    provider = OpenAICompatibleProvider(
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        model="gpt-4o-mini",
        embedding_model="text-embedding-3-small",
        client=upstream.client,
    )
    return provider, upstream


def anthropic_provider(handler) -> tuple[AnthropicProvider, FakeUpstream]:
    upstream = FakeUpstream(handler)
    provider = AnthropicProvider(
        base_url="https://api.anthropic.com",
        api_key="sk-ant",
        model="claude-3-5-sonnet",
        client=upstream.client,
    )
    return provider, upstream


@pytest.mark.asyncio
async def test_openai_completion_is_normalized() -> None:
    provider, upstream = openai_provider(lambda r: openai_completion("你好", in_tokens=11, out_tokens=3))
    result = await provider.complete(MESSAGES)
    assert result.text == "你好"
    assert result.model == "gpt-4o-mini"
    assert result.usage.input_tokens == 11
    assert result.usage.output_tokens == 3
    assert upstream.calls == 1


@pytest.mark.asyncio
async def test_anthropic_completion_is_normalized() -> None:
    provider, upstream = anthropic_provider(
        lambda r: anthropic_completion("你好", in_tokens=7, out_tokens=2)
    )
    result = await provider.complete(MESSAGES)
    assert result.text == "你好"
    assert result.usage.input_tokens == 7
    assert result.usage.output_tokens == 2
    assert upstream.calls == 1


@pytest.mark.asyncio
async def test_anthropic_puts_system_prompt_at_top_level() -> None:
    """把 system 当 messages 里的一条会 400。这条断言守住协议差异。"""
    provider, upstream = anthropic_provider(lambda r: anthropic_completion())
    await provider.complete(MESSAGES)

    import json

    body = json.loads(upstream.requests[0].content)
    assert body["system"] == "你是助手"
    assert all(message["role"] != "system" for message in body["messages"])
    assert len(body["messages"]) == 1


@pytest.mark.asyncio
async def test_openai_keeps_system_message_in_messages() -> None:
    provider, upstream = openai_provider(lambda r: openai_completion())
    await provider.complete(MESSAGES)

    import json

    body = json.loads(upstream.requests[0].content)
    assert body["messages"][0] == {"role": "system", "content": "你是助手"}


@pytest.mark.asyncio
async def test_openai_stream_yields_pieces_then_usage() -> None:
    provider, _ = openai_provider(lambda r: openai_stream(["你", "好", "世界"]))
    pieces: list[str] = []
    usage = None
    async for chunk in provider.stream(MESSAGES):
        if chunk.done:
            usage = chunk.usage
        else:
            pieces.append(chunk.text)

    assert "".join(pieces) == "你好世界"
    assert usage is not None
    assert usage.input_tokens == 50
    assert usage.output_tokens == 10


@pytest.mark.asyncio
async def test_anthropic_stream_yields_pieces_then_usage() -> None:
    provider, _ = anthropic_provider(lambda r: anthropic_stream(["你", "好"]))
    pieces: list[str] = []
    usage = None
    async for chunk in provider.stream(MESSAGES):
        if chunk.done:
            usage = chunk.usage
        else:
            pieces.append(chunk.text)

    assert "".join(pieces) == "你好"
    assert usage is not None
    # 输入来在 message_start，输出来在 message_delta，必须合并
    assert usage.input_tokens == 40
    assert usage.output_tokens == 12


@pytest.mark.asyncio
async def test_openai_embeddings_preserve_order() -> None:
    """有的网关会打乱 data 数组顺序，必须按 index 重排。"""
    def handler(request: httpx.Request) -> httpx.Response:
        # 故意倒序返回
        return httpx.Response(
            200,
            json={
                "model": "text-embedding-3-small",
                "data": [
                    {"index": 1, "embedding": [0.3, 0.4]},
                    {"index": 0, "embedding": [0.1, 0.2]},
                ],
            },
        )

    provider, _ = openai_provider(handler)
    vectors = await provider.embed(["第一段", "第二段"])
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]


@pytest.mark.asyncio
async def test_anthropic_has_no_embeddings() -> None:
    provider, upstream = anthropic_provider(lambda r: anthropic_completion())
    with pytest.raises(ProviderError, match="不提供向量接口"):
        await provider.embed(["x"])
    assert upstream.calls == 0


@pytest.mark.asyncio
async def test_upstream_error_message_does_not_leak_key() -> None:
    provider, _ = openai_provider(lambda r: error_response(401, "invalid api key"))
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete(MESSAGES)
    message = str(exc_info.value)
    assert "sk-test" not in message
    assert "401" in message or "密钥" in message or "认证" in message


@pytest.mark.asyncio
async def test_empty_api_key_sends_no_authorization_header() -> None:
    """本地网关不需要密钥。发空 Bearer 会被某些网关判成 401。"""
    upstream = FakeUpstream(lambda r: openai_completion())
    provider = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:11434/v1",
        api_key="",
        model="qwen2",
        client=upstream.client,
    )
    await provider.complete(MESSAGES)
    assert "authorization" not in {k.lower() for k in upstream.requests[0].headers}


@pytest.mark.asyncio
async def test_timeout_becomes_readable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    provider, _ = openai_provider(handler)
    with pytest.raises(ProviderError, match="超时"):
        await provider.complete(MESSAGES)


@pytest.mark.asyncio
async def test_check_rejects_empty_completion() -> None:
    """连通性测试拿到空内容要报错，不能报"连接正常"。"""
    provider, _ = openai_provider(lambda r: openai_completion(""))
    with pytest.raises(ProviderError, match="没有返回任何内容"):
        await provider.check()


@pytest.mark.asyncio
async def test_check_leaves_room_for_reasoning_tokens() -> None:
    """连通性测试给推理模型留够预算。

    5 个 token 连一句"ok"都产不出来：思考过程本身就要几百 token，
    小额度会让配置正确的实例被判成"服务返回空结果"。
    """
    provider, upstream = openai_provider(lambda r: openai_completion("ok"))
    await provider.check()
    body = json.loads(upstream.requests[0].content)
    assert body["max_tokens"] >= 256


@pytest.mark.asyncio
async def test_openai_lists_models_from_data_array() -> None:
    """设置页要下拉选模型，适配层得先把上游清单抠出来。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": "gpt-4o-mini", "object": "model"},
                    {"id": "o3-mini", "object": "model"},
                    {"id": "gpt-4o-mini", "object": "model"},
                ],
            },
        )

    provider, upstream = openai_provider(handler)
    names = await provider.list_models()
    assert names == ["gpt-4o-mini", "o3-mini"]
    assert upstream.calls == 1


@pytest.mark.asyncio
async def test_list_models_explains_missing_endpoint() -> None:
    """很多自建反代没有 /models，这时要说清是地址的问题，不是密钥。"""
    provider, _ = openai_provider(lambda r: error_response(404, "not found"))
    with pytest.raises(ProviderError, match="没有提供模型清单接口"):
        await provider.list_models()


@pytest.mark.asyncio
async def test_anthropic_lists_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        return httpx.Response(
            200, json={"data": [{"id": "claude-3-5-sonnet", "type": "model"}]}
        )

    provider, _ = anthropic_provider(handler)
    assert await provider.list_models() == ["claude-3-5-sonnet"]


def test_parse_model_names_accepts_other_shapes() -> None:
    """Ollama 给 models 数组，个别网关给裸字符串，都要认。"""
    assert parse_model_names({"models": ["qwen2", "llama3"]}) == ["qwen2", "llama3"]
    assert parse_model_names({"data": ["a", {"name": "b"}, {"model": "c"}]}) == [
        "a",
        "b",
        "c",
    ]
    assert parse_model_names({"data": []}) == []
    assert parse_model_names("nope") == []


def test_is_loopback_url_recognizes_local_hosts() -> None:
    assert is_loopback_url("http://127.0.0.1:8787/v1") is True
    assert is_loopback_url("http://localhost:11434/v1") is True
    assert is_loopback_url("http://[::1]:8080/v1") is True
    assert is_loopback_url("https://api.openai.com/v1") is False
    assert is_loopback_url("") is False


@pytest.mark.asyncio
async def test_loopback_client_bypasses_env_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """访问本地网关时不能受系统/环境变量代理影响，公网地址仍继承代理。"""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")

    local_client = create_http_client("http://127.0.0.1:8787/v1", timeout=PROBE_TIMEOUT)
    remote_client = create_http_client("https://api.example.com/v1", timeout=PROBE_TIMEOUT)
    try:
        assert local_client._mounts == {}
        assert remote_client._mounts != {}
    finally:
        await local_client.aclose()
        await remote_client.aclose()


@pytest.mark.asyncio
async def test_probe_and_models_use_short_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """check() 与 list_models() 不能沿用 120s 长超时，遇到挂死网关要快速给出超时提示。"""
    seen_timeouts: list[httpx.Timeout | float] = []
    upstream = FakeUpstream(lambda r: httpx.Response(200, json={"data": [{"id": "m1"}]}))

    def fake_create(base_url: str, *, timeout=PROBE_TIMEOUT):  # type: ignore[no-untyped-def]
        seen_timeouts.append(timeout)
        return httpx.AsyncClient(transport=upstream.client._transport, timeout=timeout)

    monkeypatch.setattr("airss.ai.openai_compatible.create_http_client", fake_create)
    monkeypatch.setattr("airss.ai.anthropic.create_http_client", fake_create)

    oa = OpenAICompatibleProvider(base_url="http://127.0.0.1:8787/v1", api_key="", model="m1")
    ant = AnthropicProvider(base_url="http://127.0.0.1:8787", api_key="k", model="m1")
    assert await oa.list_models() == ["m1"]
    assert await ant.list_models() == ["m1"]
    assert seen_timeouts == [MODELS_TIMEOUT, MODELS_TIMEOUT]

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("stalled", request=request)

    oa_timeout, _ = openai_provider(timeout_handler)
    ant_timeout, _ = anthropic_provider(timeout_handler)
    with pytest.raises(ProviderError, match="超时"):
        await oa_timeout.check()
    with pytest.raises(ProviderError, match="超时"):
        await oa_timeout.list_models()
    with pytest.raises(ProviderError, match="超时"):
        await ant_timeout.check()
    with pytest.raises(ProviderError, match="超时"):
        await ant_timeout.list_models()
