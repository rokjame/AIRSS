"""OpenAI 兼容服务商。

一个适配器覆盖 OpenAI 官方、Azure OpenAI（路径略有差异但可用 base_url 抹平）、
以及绝大多数本地网关（Ollama、vLLM、LM Studio、one-api）。

SSE 的 data 行格式是 `data: {json}`，以 `data: [DONE]` 结束。有些网关不发
`[DONE]` 而是直接断开，所以不能只靠这一行结束循环。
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

COMPLETIONS_PATH = "/chat/completions"
EMBEDDINGS_PATH = "/embeddings"
MODELS_PATH = "/models"
TIMEOUT = REQUEST_TIMEOUT
# 连通性测试的预算。推理模型的思考过程也计入 max_tokens，给小了必然空返回。
CHECK_MAX_TOKENS = 512


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        embedding_model: str | None = None,
        client: httpx.AsyncClient | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.embedding_model = embedding_model or ""
        self._client = client
        self._extra_headers = extra_headers or {}

    # ---- HTTP 细节 ----

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        # 本地网关常常不需要密钥。空字符串就干脆不发这个头，
        # 否则某些网关会拿空 Bearer 去校验然后 401。
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.update(self._extra_headers)
        return headers

    def _payload(
        self, messages: list[Message], *, max_tokens: int | None, temperature: float, stream: bool
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "stream": stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if stream:
            # 有些网关默认不带用量统计，显式要一下；
            # 不支持的网关会忽略这个字段，不影响功能
            payload["stream_options"] = {"include_usage": True}
        return payload

    async def _client_or_new(
        self, *, timeout: float | httpx.Timeout = TIMEOUT
    ) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return create_http_client(self.base_url, timeout=timeout), True

    # ---- 非流式 ----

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
                f"{self.base_url}{COMPLETIONS_PATH}",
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

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("AI 服务返回了空结果")
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first, dict) else None
        text = str(message.get("content") or "") if isinstance(message, dict) else ""

        return Completion(
            text=text.strip(),
            model=str(data.get("model") or self.model),
            usage=_usage_of(data),
            raw=data,
        )

    async def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> Completion:
        return await self._complete(messages, max_tokens=max_tokens, temperature=temperature)

    # ---- 流式 ----

    async def stream(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> AsyncIterator[Chunk]:
        client, owned = await self._client_or_new()
        try:
            async with client.stream(
                "POST",
                f"{self.base_url}{COMPLETIONS_PATH}",
                headers=self._headers(),
                json=self._payload(
                    messages, max_tokens=max_tokens, temperature=temperature, stream=True
                ),
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise ProviderError(_error_message(response.status_code, body))

                usage: Usage | None = None
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    payload = line[len("data:") :].strip()
                    if payload == "[DONE]":
                        break

                    try:
                        event = json.loads(payload)
                    except json.JSONDecodeError:
                        # 有的网关会塞非 JSON 的心跳，跳过即可
                        log.debug("无法解析的流式片段：%r", payload[:120])
                        continue
                    if not isinstance(event, dict):
                        continue

                    if isinstance(event.get("usage"), dict):
                        usage = _usage_of(event)

                    delta = _delta_text(event)
                    if delta:
                        yield Chunk(text=delta)

                yield Chunk(done=True, usage=usage)
        except httpx.TimeoutException:
            raise ProviderError("AI 服务响应超时") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        finally:
            if owned:
                await client.aclose()

    # ---- 向量 ----

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.embedding_model:
            raise ProviderError("未配置向量模型")
        client, owned = await self._client_or_new()
        try:
            response = await client.post(
                f"{self.base_url}{EMBEDDINGS_PATH}",
                headers=self._headers(),
                json={"model": self.embedding_model, "input": texts},
            )
            _raise_for_status(response)
            data = _as_dict(response)
        except httpx.TimeoutException:
            raise ProviderError("AI 服务响应超时") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        finally:
            if owned:
                await client.aclose()

        items = data.get("data")
        if not isinstance(items, list):
            raise ProviderError("向量接口返回了无法识别的结果")
        # 按 index 排序：并发请求多个文本时，返回顺序不保证与输入一致
        ordered = sorted(iter(items), key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0)
        vectors: list[list[float]] = []
        for item in ordered:
            embedding = item.get("embedding") if isinstance(item, dict) else None
            if not isinstance(embedding, list):
                raise ProviderError("向量接口返回了无法识别的结果")
            vectors.append([float(value) for value in embedding])
        return vectors

    async def check(self) -> str:
        """连通性测试：发一条极短请求，返回实际模型标识。

        max_tokens 不能给小值：推理模型（DeepSeek、Nemotron 之类）会先把
        预算烧在 reasoning 上，5 个 token 连一句"ok"都产不出来，测试就
        会报成"服务返回了空结果"，看起来像配置填错了。
        """
        result = await self._complete(
            [Message(role="user", content="说\"ok\"")],
            max_tokens=CHECK_MAX_TOKENS,
            timeout=PROBE_TIMEOUT,
            timeout_message="AI 服务连通性测试超时，请检查网关响应或模型是否可用",
        )
        if not result.text:
            raise ProviderError("AI 服务没有返回任何内容，请检查模型名称是否可用")
        return result.model

    async def list_models(self) -> list[str]:
        """拉网关的模型清单，给设置页做下拉。

        不少网关（尤其自建反代）没实现 `/models`，所以 404 单独说清楚，
        否则管理员会以为是密钥问题。
        """
        client, owned = await self._client_or_new(timeout=MODELS_TIMEOUT)
        try:
            response = await client.get(
                f"{self.base_url}{MODELS_PATH}", headers=self._headers()
            )
            if response.status_code == 404:
                raise ProviderError("该服务地址没有提供模型清单接口，请手工填写模型名称")
            _raise_for_status(response)
            data = _as_dict(response)
        except httpx.TimeoutException:
            raise ProviderError("获取模型清单响应超时，请检查网关状态或手工填写模型名称") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接 AI 服务：{exc}") from None
        finally:
            if owned:
                await client.aclose()

        names = parse_model_names(data)
        if not names:
            raise ProviderError("服务地址返回的模型清单是空的")
        return names


def _delta_text(event: dict[str, object]) -> str:
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    delta = first.get("delta")
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str):
            return content
    # 少数网关仍用 message 字段发流式片段
    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content
    return ""


def _usage_of(data: dict[str, object]) -> Usage:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return Usage()
    return Usage(
        input_tokens=int(usage.get("prompt_tokens") or 0),
        output_tokens=int(usage.get("completion_tokens") or 0),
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
    """上游错误转人话。绝不把 Authorization 头带进消息。"""
    detail = ""
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or "")
        elif isinstance(error, str):
            detail = error
        if not detail:
            detail = str(parsed.get("message") or "")

    if status == 401:
        return "AI 密钥无效或已过期"
    if status == 403:
        return "AI 服务拒绝了这次请求（可能是地区或权限限制）"
    if status == 404:
        return "AI 接口路径不存在，请检查服务地址是否包含 /v1"
    if status == 429:
        return "AI 服务限流，请稍后重试"
    if status >= 500:
        return f"AI 服务内部错误（HTTP {status}）"
    return f"AI 请求失败（HTTP {status}）{('：' + detail) if detail else ''}"


__all__ = ["OpenAICompatibleProvider"]
