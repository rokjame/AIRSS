"""SSE 输出。

不用 WebSocket 的理由：这里只有服务端 → 客户端的单向流，WebSocket
要额外处理握手、心跳帧、断线重连；而 SSE 就是 chunked HTTP，浏览器
原生 `EventSource` 自带重连，反向代理只要关掉缓冲就能用。

三个必须处理的细节：
1. **心跳**：中间代理与手机运营商常在 60 秒空闲后掐断连接。每 15 秒发
   一行注释（`:` 开头）能保活，客户端会忽略它。
2. **`X-Accel-Buffering: no`**：nginx 默认缓冲响应体，不关掉的话
   用户会看到"转圈很久然后一次性刷出全文"。
3. **客户端断开要能感知**：生成器被取消时要停掉上游请求，不然用户
   划走页面，服务端还在为它烧 token。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from fastapi.responses import StreamingResponse

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15.0

SSE_HEADERS = {
    "Cache-Control": "no-store",
    "Connection": "keep-alive",
    # 让 nginx 不缓冲；其他代理大多认这个头
    "X-Accel-Buffering": "no",
}


def event(data: str, *, name: str = "") -> str:
    """拼一条 SSE 消息。

    data 里如果有换行必须逐行加 `data:` 前缀，否则客户端只会收到第一行。
    """
    lines = [f"event: {name}"] if name else []
    for line in data.split("\n"):
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"


class Frame(str):
    """已经拼好的完整帧。

    生成器大多只产裸文本，由 `with_heartbeat` 统一包装；但带事件名的帧
    （错误、引用）必须原样透传，否则会被包成 `data: event: error` 这种
    客户端看不懂的东西——用户会看到一段 JSON 混进回答里。
    """


def comment(text: str = "ping") -> str:
    return f": {text}\n\n"


async def with_heartbeat(
    source: AsyncIterator[str], *, interval: float = HEARTBEAT_SECONDS
) -> AsyncIterator[str]:
    """在上游安静时插入心跳。

    做法是让"取下一块"与"睡 interval 秒"赛跑：谁先完成走谁。
    不能用 `asyncio.wait_for` 包住上游——超时会把生成器取消掉。
    """
    iterator = source.__aiter__()
    pending: asyncio.Task[str] | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(iterator.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield comment()
                continue
            task, pending = pending, None
            try:
                chunk = task.result()
            except StopAsyncIteration:
                return
            # Frame 是完整帧，再包一层会让客户端把 "event: error" 当成正文
            yield chunk if isinstance(chunk, Frame) else event(chunk)
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            try:
                await pending
            except (asyncio.CancelledError, StopAsyncIteration):
                pass
        # 显式关闭上游：生成器里的 finally 才有机会取消 httpx 请求
        aclose = getattr(iterator, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:  # noqa: BLE001 - 关闭失败不该影响响应结束
                log.debug("关闭上游流时出错", exc_info=True)


def stream_response(
    source: AsyncIterator[str],
    *,
    heartbeat: float = HEARTBEAT_SECONDS,
    extra_headers: dict[str, str] | None = None,
) -> StreamingResponse:
    headers = dict(SSE_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    return StreamingResponse(
        with_heartbeat(source, interval=heartbeat),
        media_type="text/event-stream",
        headers=headers,
    )


def error_event(message: str) -> str:
    """流已经开始后出错，只能靠事件体传达——此时换不了状态码。"""
    return Frame(event(json.dumps({"error": message}, ensure_ascii=False), name="error"))


def named_event(payload: str, name: str) -> str:
    """带事件名的完整帧。用于流末尾的附加数据（如引用编号）。"""
    return Frame(event(payload, name=name))


__all__ = [
    "HEARTBEAT_SECONDS",
    "SSE_HEADERS",
    "Frame",
    "comment",
    "error_event",
    "event",
    "named_event",
    "stream_response",
    "with_heartbeat",
]
