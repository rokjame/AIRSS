"""AI 服务的公共类型。

服务商之间的差异被收敛到这里：两个适配器最终都产出一个 `Completion`
或一串 `Chunk`，上层不需要知道对面是 OpenAI 还是 Anthropic。
"""

from __future__ import annotations

import ipaddress
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol
from urllib.parse import urlparse

import httpx

REQUEST_TIMEOUT = 120.0
# 连通性测试与模型列表属于配置探测，遇到挂起网关应快速失败而非阻塞两分钟。
PROBE_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
MODELS_TIMEOUT = httpx.Timeout(12.0, connect=5.0)


def is_loopback_url(url: str) -> bool:
    """判断地址是否指向本机回环（localhost / 127.0.0.0/8 / ::1）。

    访问本机网关（如 Ollama / LM Studio / SeekSwitch）时若走环境变量代理，
    请求常被代理拦截或挂死；识别回环地址以显式禁用系统代理继承。
    """
    raw = url.strip()
    if not raw:
        return False
    parsed = urlparse(raw if "://" in raw else f"http://{raw}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def create_http_client(
    base_url: str, *, timeout: float | httpx.Timeout = REQUEST_TIMEOUT
) -> httpx.AsyncClient:
    """构造上游 HTTP 客户端；对回环地址禁用环境代理以避免本地网关被代理劫持。"""
    return httpx.AsyncClient(
        timeout=timeout,
        trust_env=not is_loopback_url(base_url),
    )

Role = Literal["system", "user", "assistant"]

# 用途决定用哪把模型、记到哪条用量、算在哪个预算里。
# 取值固定，别让界面随便传字符串进来——否则用量报表会碎成几十行。
FEATURE_SUMMARY = "summary"
FEATURE_TRANSLATE = "translate"
FEATURE_CHAT = "chat"
FEATURE_BATCH = "batch"
FEATURE_TAGGING = "tagging"
FEATURE_EMBEDDING = "embedding"

FEATURES = (
    FEATURE_SUMMARY,
    FEATURE_TRANSLATE,
    FEATURE_CHAT,
    FEATURE_BATCH,
    FEATURE_TAGGING,
    FEATURE_EMBEDDING,
)

# 后台管线。预算紧张时先停这些，用户主动点的单篇操作排在后面。
BACKGROUND_FEATURES = frozenset({FEATURE_TAGGING, FEATURE_EMBEDDING})


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    usage: Usage
    # 上游原文，排障时看。不进缓存也不给学生看
    raw: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Chunk:
    """流式片段。`done=True` 的那一片携带 usage。"""

    text: str = ""
    done: bool = False
    usage: Usage | None = None


class AiError(RuntimeError):
    """AI 相关错误的总基类，message 可直接展示。

    放在 types.py 而不是 service.py：`ProviderError` 也要挂在这棵树上，
    否则上层的 `except AiError` 抓不到上游故障，只能落到 `except Exception`
    打一整段 traceback。上游掉线是可预期的降级场景，不该按代码缺陷报。
    """


class ProviderError(AiError):
    """上游调用失败。message 面向用户，不含密钥与请求头。"""


class Provider(Protocol):
    name: str
    model: str

    async def complete(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> Completion: ...

    def stream(
        self, messages: list[Message], *, max_tokens: int | None = None, temperature: float = 0.3
    ) -> AsyncIterator[Chunk]: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def list_models(self) -> list[str]: ...


def parse_model_names(data: object) -> list[str]:
    """从各家 `/models` 响应里抠出模型标识。

    OpenAI 与多数网关给 `{"data": [{"id": ...}]}`，Ollama 风格给
    `{"models": [...]}`，个别网关的元素是裸字符串。保持顺序去重，
    让下拉里的排列与上游一致——管理员找人名时靠的是记忆中的顺序。
    """
    if not isinstance(data, dict):
        return []
    raw = data.get("data")
    if not isinstance(raw, list):
        raw = data.get("models")
    if not isinstance(raw, list):
        return []

    names: list[str] = []
    for item in raw:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = str(item.get("id") or item.get("name") or item.get("model") or "")
        else:
            continue
        name = name.strip()
        if name and name not in names:
            names.append(name)
    return names


def estimate_tokens(text: str) -> int:
    """粗估 token 数。

    中日韩字符按 1 字符 ≈ 1 token，拉丁文本按 4 字符 ≈ 1 token。
    只用于截断判断与预算预检，真实用量以服务商返回为准——
    猜错会让预算少算或多算，但不该让功能失效。
    """
    if not text:
        return 0
    wide = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff")
    narrow = len(text) - wide
    return wide + (narrow + 3) // 4


__all__ = [
    "BACKGROUND_FEATURES",
    "FEATURE_BATCH",
    "FEATURE_CHAT",
    "FEATURE_EMBEDDING",
    "FEATURE_SUMMARY",
    "FEATURE_TAGGING",
    "FEATURE_TRANSLATE",
    "FEATURES",
    "MODELS_TIMEOUT",
    "PROBE_TIMEOUT",
    "REQUEST_TIMEOUT",
    "AiError",
    "Chunk",
    "Completion",
    "Message",
    "Provider",
    "ProviderError",
    "Role",
    "Usage",
    "create_http_client",
    "estimate_tokens",
    "is_loopback_url",
    "parse_model_names",
]
