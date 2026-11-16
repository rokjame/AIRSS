"""假上游：一条 httpx.MockTransport 同时扮演两种协议。

用真实 provider 代码打这个假服务，测的才是适配层的解析与错误处理，
而不是"我们 mock 了什么就返回什么"。
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx


def openai_completion(
    text: str = "摘要内容", *, model: str = "gpt-4o-mini", in_tokens: int = 100, out_tokens: int = 20
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": in_tokens, "completion_tokens": out_tokens},
        },
    )


def anthropic_completion(
    text: str = "摘要内容", *, model: str = "claude-3-5-sonnet", in_tokens: int = 90, out_tokens: int = 18
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": in_tokens, "output_tokens": out_tokens},
        },
    )


def openai_stream(chunks: list[str], *, model: str = "gpt-4o-mini") -> httpx.Response:
    """拼一段 SSE 响应体。最后一帧带 usage，再以 [DONE] 结束。"""
    lines: list[str] = []
    for piece in chunks:
        payload = {"model": model, "choices": [{"delta": {"content": piece}}]}
        lines.append(f"data: {json.dumps(payload, ensure_ascii=False)}")
    lines.append(
        "data: "
        + json.dumps(
            {
                "model": model,
                "choices": [{"delta": {}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            }
        )
    )
    lines.append("data: [DONE]")
    body = "\n\n".join(lines) + "\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def anthropic_stream(chunks: list[str], *, model: str = "claude-3-5-sonnet") -> httpx.Response:
    """Anthropic 的流式是 event: + data: 两行一组。"""
    blocks: list[str] = []
    blocks.append(
        "event: message_start\ndata: "
        + json.dumps(
            {
                "type": "message_start",
                "message": {"model": model, "usage": {"input_tokens": 40, "output_tokens": 0}},
            }
        )
    )
    for piece in chunks:
        blocks.append(
            "event: content_block_delta\ndata: "
            + json.dumps(
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": piece}},
                ensure_ascii=False,
            )
        )
    blocks.append(
        "event: message_delta\ndata: "
        + json.dumps({"type": "message_delta", "usage": {"output_tokens": 12}})
    )
    blocks.append("event: message_stop\ndata: " + json.dumps({"type": "message_stop"}))
    return httpx.Response(
        200, text="\n\n".join(blocks) + "\n\n", headers={"content-type": "text/event-stream"}
    )


def openai_embeddings(vectors: list[list[float]], *, model: str = "text-embedding-3-small") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "data": [
                {"index": index, "embedding": vector} for index, vector in enumerate(vectors)
            ],
            "usage": {"prompt_tokens": 10, "total_tokens": 10},
        },
    )


def error_response(status: int, message: str = "upstream error") -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": message}})


class FakeUpstream:
    """可编程的假上游。记录每次请求，便于断言"只打了一次"。"""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    @property
    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    @property
    def calls(self) -> int:
        return len(self.requests)


def fixed(response_factory: Callable[[], httpx.Response]) -> FakeUpstream:
    return FakeUpstream(lambda request: response_factory())
