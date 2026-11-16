"""SSE：分帧格式、心跳、客户端断开时收尾。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import pytest

from airss.api.sse import comment, error_event, event, with_heartbeat


def test_event_formats_data_lines() -> None:
    assert event("hello") == "data: hello\n\n"


def test_event_prefixes_every_line() -> None:
    """data 里有换行时，只给第一行加前缀会让客户端丢掉其余内容。"""
    payload = event("第一行\n第二行")
    assert payload == "data: 第一行\ndata: 第二行\n\n"


def test_named_event() -> None:
    assert event("x", name="delta").startswith("event: delta\ndata: x")


def test_comment_frame() -> None:
    # 注释帧必须以冒号开头，客户端会静默忽略
    assert comment() == ": ping\n\n"


def test_error_event_is_json() -> None:
    frame = error_event("预算不足")
    assert frame.startswith("event: error\n")
    body = frame.split("data: ", 1)[1].strip()
    assert json.loads(body) == {"error": "预算不足"}


async def collect(iterator: AsyncIterator[str]) -> list[str]:
    return [chunk async for chunk in iterator]


@pytest.mark.asyncio
async def test_passthrough_when_fast() -> None:
    async def source() -> AsyncIterator[str]:
        for piece in ("a", "b", "c"):
            yield piece

    frames = await collect(with_heartbeat(source(), interval=5.0))
    assert frames == ["data: a\n\n", "data: b\n\n", "data: c\n\n"]


@pytest.mark.asyncio
async def test_heartbeat_when_source_is_slow() -> None:
    """中间代理会在空闲约 60 秒后掐断连接，所以安静时必须发心跳。"""

    async def source() -> AsyncIterator[str]:
        yield "first"
        await asyncio.sleep(0.3)
        yield "second"

    frames = await collect(with_heartbeat(source(), interval=0.05))
    assert frames[0] == "data: first\n\n"
    assert any(frame.startswith(":") for frame in frames)
    assert frames[-1] == "data: second\n\n"


@pytest.mark.asyncio
async def test_upstream_is_closed_when_client_stops_reading() -> None:
    """用户关掉页面时要能停掉上游，否则服务端还在为它烧 token。"""
    closed = {"value": False}

    async def source() -> AsyncIterator[str]:
        try:
            index = 0
            while True:
                index += 1
                yield f"chunk-{index}"
                await asyncio.sleep(0.01)
        finally:
            closed["value"] = True

    stream = with_heartbeat(source(), interval=5.0)
    first = await stream.__anext__()
    assert first == "data: chunk-1\n\n"
    await stream.aclose()

    assert closed["value"] is True


@pytest.mark.asyncio
async def test_named_frame_is_not_wrapped_again() -> None:
    """已经拼好的帧不能再套一层 data:，否则客户端会把事件名当正文。"""
    from airss.api.sse import named_event

    async def source() -> AsyncIterator[str]:
        yield "正文"
        yield named_event('{"citations": []}', "citations")

    frames = await collect(with_heartbeat(source(), interval=5.0))
    assert frames[0] == "data: 正文\n\n"
    assert frames[1].startswith("event: citations\ndata: ")
    assert frames[1].count("data:") == 1


@pytest.mark.asyncio
async def test_empty_source_produces_nothing() -> None:
    async def source() -> AsyncIterator[str]:
        if False:  # pragma: no cover - 只为让它是生成器
            yield ""

    assert await collect(with_heartbeat(source(), interval=5.0)) == []


@pytest.mark.asyncio
async def test_pending_chunk_is_not_lost_by_heartbeat() -> None:
    """心跳与取块赛跑时，已经取到的块不能因为超时被丢弃。"""

    async def source() -> AsyncIterator[str]:
        await asyncio.sleep(0.02)
        yield "slow-arrival"

    frames = await collect(with_heartbeat(source(), interval=0.5))
    assert "data: slow-arrival\n\n" in frames
