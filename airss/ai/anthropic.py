"""Anthropic 适配器。

与 OpenAI 兼容协议的差别都在这里消化：

1. 系统提示是顶层 `system` 字段，不是 messages 里的一条
   （旧的 `system` role 在新模型上会直接 400）
2. 流式事件是 `event: xxx` + `data: {...}` 两行一组，不是裸 data 行
3. 用量字段叫 `input_tokens` / `output_tokens`，且在 `message_start`
   与 `message_delta` 两处分别给出
4. 必填 `max_tokens`

如果把这些 if-else 撒到业务代码里，每加一个服务商就要改一遍全部功能。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import httpx

from airss.ai.types import (
    MODELS_TIMEOUT,
    PROBE_TIMEOUT,
    REQUEST_TIMEOUT,
    Chunk,
    Completion,
    Message,
    ProviderError,
    Usage,
    create_http_client,
    parse_model_names,
)

log = logging.getLogger(__name__)

MESSAGES_PATH = "/v1/messages"
# Anthropic 也提供了模型清单，但只在不带版本前缀的根路径上
MODELS_PATH = "/v1/models"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 4096
# 连通性测试的预算。新版 Claude 会先产出思考片段，5 个 token 留不下正文。
CHECK_MAX_TOKENS = 512
TIMEOUT = REQUEST_TIMEOUT


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        # base_url 可能写成 https://api.anthropic.com 或 .../v1
        cleaned = base_url.rstrip("/")
        if cleaned.endswith("/v1"):
            cleaned = cleaned[: -len("/v1")]
        self.base_url = cleaned
        self.api_key = api_key
        self.model = model
        self._client = client

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }

    def _payload(
        self,
        messages: list[Message],
        *,
        max_tokens: int | None,
        temperature: float,
        stream: bool,
    ) -> dict[str, object]:
        system_parts = [m.content for m in messages if m.role == "system"]
        turns = [
            {"role": m.role, "content": m.content} for m in messages if m.role != "system"
        ]
        if not turns:
            # Anthropic 要求至少一条 user 消息
            turns = [{"role": "user", "content": "\n".join(system_parts) or "hi"}]
            system_parts = []

        payload: dict[str, object] = {
            "model": self.model,
            "messages": turns,
            "max_tokens": max_tokens or DEFAULT_MAX_TOKENS,
            "temperature": temperature,
            "stream": stream,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        return payload

    async def _client_or_new(
        self, *, timeout: float | httpx.Timeout = TIMEOUT
    ) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return create_http_client(self.base_url, timeout=timeout), True

    async def _complete(
        self,
        messages: list[Message],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.3,
        timeout: float | httpx.Timeout = TIMEOUT,
        timeout_message: str = "AI 服务响应超时",
    ) -> Completion:
        client, owned = await self._client_or_new(timeout=timeout)
        try:
            response = await client.post(
                f"{self.base_url}{MESSAGES_PATH}",
                headers=self._headers(),
                json=self._payload(
                    messages, max_tokens=max_tokens, temperature=temperature, stream=False
                ),
            )
            _raise_for_status(response)
            data = _as_dict(response)
        except httpx.TimeoutException:
            raise ProviderError(timeout_message) from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        finally:
            if owned:
                await client.aclose()

        return Completion(
            text=_text_of(data).strip(),
            model=str(data.get("model") or self.model),
            usage=_usage_of(data),
            raw=data,
        )

    async def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> Completion:
        return await self._complete(messages, max_tokens=max_tokens, temperature=temperature)

    async def stream(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> AsyncIterator[Chunk]:
        client, owned = await self._client_or_new()
        try:
            async with client.stream(
                "POST",
                f"{self.base_url}{MESSAGES_PATH}",
                headers=self._headers(),
                json=self._payload(
                    messages, max_tokens=max_tokens, temperature=temperature, stream=True
                ),
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(_error_message(response.status_code, body))

                input_tokens = 0
                output_tokens = 0
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[len("data:") :].strip()
                    if not payload:
                        continue
                    try:
                        event = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue

                    kind = event.get("type")
                    if kind == "message_start":
                        message = event.get("message")
                        if isinstance(message, dict):
                            usage = message.get("usage")
                            if isinstance(usage, dict):
                                input_tokens = int(usage.get("input_tokens") or 0)
                    elif kind == "content_block_delta":
                        delta = event.get("delta")
                        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
                            yield Chunk(text=str(delta["text"]))
                    elif kind == "message_delta":
                        usage = event.get("usage")
                        if isinstance(usage, dict):
                            output_tokens = int(usage.get("output_tokens") or 0)
                    elif kind == "error":
                        error = event.get("error")
                        message = ""
                        if isinstance(error, dict):
                            message = str(error.get("message") or "")
                        raise ProviderError(f"AI 服务返回错误：{message}")

                yield Chunk(
                    done=True,
                    usage=Usage(input_tokens=input_tokens, output_tokens=output_tokens),
                )
        except httpx.TimeoutException:
            raise ProviderError("AI 服务响应超时") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        finally:
            if owned:
                await client.aclose()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        # Anthropic 没有向量接口。硬做会让人以为配了就能用语义检索，
        # 不如明确说不支持，由上层提示管理员另配向量服务。
        _ = texts
        raise ProviderError("Anthropic 不提供向量接口，语义检索需要另配 OpenAI 兼容服务")

    async def check(self) -> str:
        # 预算给足：新版 Claude 也会先产出思考片段，5 个 token 可能一个
        # 字符都留不下来，测试会误报成"模型不可用"。
        result = await self._complete(
            [Message(role="user", content="说\"ok\"")],
            max_tokens=CHECK_MAX_TOKENS,
            timeout=PROBE_TIMEOUT,
            timeout_message="AI 服务连通性测试超时，请检查网关响应或模型是否可用",
        )
        return result.model

    async def list_models(self) -> list[str]:
        client, owned = await self._client_or_new(timeout=MODELS_TIMEOUT)
        try:
            response = await client.get(f"{self.base_url}{MODELS_PATH}", headers=self._headers())
            if response.status_code == 404:
                raise ProviderError("该服务地址没有提供模型清单接口，请手工填写模型名称")
            if response.status_code >= 400:
                raise ProviderError(
                    _error_message(response.status_code, response.content)
                )
            data = response.json()
        except httpx.TimeoutException:
            raise ProviderError("获取模型清单响应超时，请检查网关状态或手工填写模型名称") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        except ValueError:
            raise ProviderError("AI 服务返回的不是 JSON") from None
        finally:
            if owned:
                await client.aclose()

        names = parse_model_names(data)
        if not names:
            raise ProviderError("服务地址返回的模型清单是空的")
        return names


def _text_of(data: dict[str, object]) -> str:
    content = data.get("content")
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts)


def _usage_of(data: dict[str, object]) -> Usage:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return Usage()
    return Usage(
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
    )


def _as_dict(response: httpx.Response) -> dict[str, object]:
    try:
        data = response.json()
    except ValueError:
        raise ProviderError("AI 服务返回的不是 JSON") from None
    if not isinstance(data, dict):
        raise ProviderError("AI 服务返回了无法识别的结果")
    return data


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    raise ProviderError(_error_message(response.status_code, response.content))


def _error_message(status: int, body: bytes) -> str:
    detail = ""
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or "")

    if status == 401:
        return "AI 密钥无效或已过期"
    if status == 403:
        return "AI 服务拒绝了这次请求"
    if status == 404:
        return "AI 接口路径不存在，请检查服务地址"
    if status == 429:
        return "AI 服务限流，请稍后重试"
    if status >= 500:
        return f"AI 服务内部错误（HTTP {status}）"
    return f"AI 请求失败（HTTP {status}）{('：' + detail) if detail else ''}"


__all__ = ["AnthropicProvider"]
