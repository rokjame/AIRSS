"""AI 能力的统一入口。

所有上层调用都从这里走，而不是直接拿 provider：只有这样才能在一处
保证"预算检查 → 缓存查找 → 调上游 → 记用量 → 写缓存"这个顺序不被漏掉。
散着写的话，早晚会有一个新加的功能忘了记用量，预算从此失真。

降级是这里的一等公民：没配置时抛出 `AiNotConfigured`，上层把它翻成
一个 200 的"未启用"响应，而不是 500——阅读器的主功能不依赖 AI。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass, replace
from datetime import datetime

from airss.ai import cache as ai_cache
from airss.ai import usage as ai_usage
from airss.ai.config import AiConfig, build_provider
from airss.ai.crypto import SecretBox
from airss.ai.prompts import Prompt
from airss.ai.types import (
    FEATURE_SUMMARY,
    FEATURE_TRANSLATE,
    AiError,
    Message,
    Provider,
    ProviderError,
    Usage,
    estimate_tokens,
)
from airss.store.db import Database

log = logging.getLogger(__name__)

# 单次输入的字符上限。超过就按段落截断，交给上层标注"内容被截断"。
MAX_INPUT_CHARS = 24_000
# 推理模型的思考过程也占 max_tokens。给 1200 时常见的结局是思考用掉
# 八九百、正文被截断成空串，所以这里留足余量。它是上限不是花费：
# 不需要这么多 token 的模型会提前收尾，不会因此多花钱。
DEFAULT_MAX_TOKENS = 3000
TRANSLATE_MAX_TOKENS = 4000


class AiNotConfigured(AiError):
    """实例还没有可用的 AI 配置。"""


class AiTruncated(AiError):
    """正文超长被截断。不是失败，上层据此提示用户。"""


@dataclass(frozen=True)
class AiResult:
    text: str
    model: str
    usage: Usage
    cached: bool
    truncated: bool = False


@dataclass(frozen=True)
class ArticleText:
    """喂给模型的一篇文章。body 是纯文本，不是 HTML。"""

    title: str
    body: str

    @property
    def truncated_prompt(self) -> tuple[str, bool]:
        return truncate(self.body)


def truncate(text: str, limit: int = MAX_INPUT_CHARS) -> tuple[str, bool]:
    """按段落边界截断。

    硬切会在句子中间断掉，模型容易把半句话当成完整意思。
    先按段落累加，超了就停；如果第一段本身就超长，才退回按字符切。
    """
    if len(text) <= limit:
        return text, False

    kept: list[str] = []
    used = 0
    for paragraph in text.split("\n\n"):
        # +2 是分隔符，估算余量时算进去
        if used + len(paragraph) + 2 > limit:
            break
        kept.append(paragraph)
        used += len(paragraph) + 2

    if not kept:
        return text[:limit], True
    return "\n\n".join(kept), True


class AiService:
    """一次请求内的 AI 门面。持有 db / 配置 / 密钥箱。"""

    def __init__(
        self,
        db: Database,
        *,
        config: AiConfig,
        box: SecretBox,
        now: datetime,
        provider: Provider | None = None,
    ) -> None:
        self.db = db
        self.config = config
        self.box = box
        self.now = now
        # 允许注入假 provider（测试）或复用一个长连接客户端
        self._provider = provider

    # ---- 状态 ----

    @property
    def configured(self) -> bool:
        return self.config.configured

    def require_configured(self) -> None:
        if not self.config.configured:
            raise AiNotConfigured(
                "本实例还没有配置 AI 服务。请管理员在设置里填写服务地址与模型名称。"
            )

    def resolve_model(self, feature: str, *, model: str = "") -> tuple[AiConfig, str]:
        """解析本次调用实际使用的配置与模型名；允许按请求临时切换模型。"""
        override = model.strip()
        if override:
            if len(override) > 128 or any(ch.isspace() for ch in override):
                raise ValueError("模型名称格式无效")
            models = replace(self.config.models, default=override, chat=override)
            return replace(self.config, models=models), override
        resolved = self.config.models.for_feature(feature) or self.config.models.default
        return self.config, resolved

    def provider_for(self, feature: str, *, model: str = "") -> Provider:
        if self._provider is not None:
            return self._provider
        cfg, _ = self.resolve_model(feature, model=model)
        return build_provider(cfg, feature=feature)

    # ---- 核心路径 ----

    async def run(
        self,
        *,
        feature: str,
        prompt: Prompt,
        values: dict[str, str],
        cache_content: str | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        use_cache: bool = True,
        lang: str = "",
        model: str = "",
    ) -> AiResult:
        """跑一次非流式调用。

        `cache_content` 是参与内容指纹的原文。传 None 表示不缓存
        （例如带用户追问的问答，同一篇文可以问出无数种结果）。
        """
        self.require_configured()

        _, resolved_model = self.resolve_model(feature, model=model)
        key = ""
        if use_cache and cache_content is not None:
            key = ai_cache.cache_key(
                content_hash_value=ai_cache.content_hash(cache_content),
                feature=feature,
                model=resolved_model,
                prompt_version=prompt.version,
                # 目标语言必须进缓存键：同一段正文译成中英文是两份结果。
                # 优先用调用方给的（这次请求的目标语言），否则退回配置里的。
                lang=lang or (self.config.target_language if feature == FEATURE_TRANSLATE else ""),
            )
            hit = await ai_cache.get(self.db, key, now=self.now)
            if hit is not None:
                text = hit.payload.get("text")
                model_used = hit.payload.get("model")
                if isinstance(text, str) and text:
                    return AiResult(
                        text=text,
                        model=str(model_used or resolved_model),
                        usage=Usage(),
                        cached=True,
                    )

        messages = [
            Message(role="system", content=prompt.system),
            Message(role="user", content=prompt.render(**values)),
        ]

        await ai_usage.check_budget(
            self.db,
            feature=feature,
            limit_micros=self.config.monthly_budget_micros,
            now=self.now,
            model=resolved_model,
        )

        provider = self.provider_for(feature, model=model)
        completion = await provider.complete(messages, max_tokens=max_tokens)
        await ai_usage.record(
            self.db,
            feature=feature,
            model=completion.model,
            usage=completion.usage,
            now=self.now,
        )

        result = AiResult(
            text=completion.text,
            model=completion.model,
            usage=completion.usage,
            cached=False,
        )
        if not completion.text:
            # 空结果多半是推理模型把 max_tokens 全花在思考上，正文被截成空串。
            # 这种结果既不能给用户看，更不能进缓存——缓存了就是永久空摘要，
            # 连换模型重新生成都会被"命中缓存"挡住。
            raise ProviderError("AI 服务没有返回内容，可能是模型把预算用在了推理上，请换一个模型重试")
        if key:
            await ai_cache.put(
                self.db,
                key,
                feature=feature,
                payload={"text": completion.text, "model": completion.model},
                now=self.now,
            )
        return result

    async def stream(
        self,
        *,
        feature: str,
        prompt: Prompt,
        values: dict[str, str],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        model: str = "",
    ) -> AsyncIterator[str]:
        """流式生成，只吐文本片段。

        不写缓存：流式结果可能被用户中途掐断，把半截回答存下来会让
        下次打开看到残缺内容。流式结束后如需缓存由调用方再补一次
        （批量总结就是这么做）。

        用量记录有个坑：客户端中途断开时本协程收到 GeneratorExit，
        在 `finally` 里 await 数据库会抛 "async generator ignored
        GeneratorExit"。所以这里先累积已产出的文本，正常结束就直接
        await 记；异常/断开时改用 create_task 把记录甩出去。
        """
        self.require_configured()

        _, resolved_model = self.resolve_model(feature, model=model)
        await ai_usage.check_budget(
            self.db,
            feature=feature,
            limit_micros=self.config.monthly_budget_micros,
            now=self.now,
            model=resolved_model,
        )

        messages = [
            Message(role="system", content=prompt.system),
            Message(role="user", content=prompt.render(**values)),
        ]
        provider = self.provider_for(feature, model=model)

        parts: list[str] = []
        usage: Usage | None = None
        finished = False
        try:
            async for chunk in provider.stream(messages, max_tokens=max_tokens):
                if chunk.done:
                    usage = chunk.usage
                    finished = True
                    break
                if chunk.text:
                    parts.append(chunk.text)
                    yield chunk.text
            if finished and not parts:
                # 一个字都没吐出来，多半是推理预算把正文挤没了。抛出去让
                # 上层发一条 error 事件——比让用户看到一片空白强。
                raise ProviderError(
                    "AI 服务没有返回内容，可能是模型把预算用在了推理上，请换一个模型重试"
                )
        finally:
            # 上游没给 usage（断开、老网关）就按已产出的文本估一个，
            # 否则反复"点开就关"可以无限消耗预算而不留痕迹
            effective = usage or Usage(
                input_tokens=estimate_tokens(prompt.render(**values)),
                output_tokens=estimate_tokens("".join(parts)),
            )
            if finished:
                await ai_usage.record(
                    self.db, feature=feature, model=resolved_model, usage=effective, now=self.now
                )
            else:
                _fire_and_forget(
                    ai_usage.record(
                        self.db, feature=feature, model=resolved_model, usage=effective, now=self.now
                    )
                )


async def service_for(
    db: Database,
    box: SecretBox,
    *,
    now: datetime,
    config: AiConfig | None = None,
) -> AiService:
    """按当前配置造一个服务实例。配置每次都从库里读，管理员改完立即生效。"""
    resolved = config
    if resolved is None:
        from airss.ai.config import load as load_config

        resolved = await load_config(db, box)
    return AiService(db, config=resolved, box=box, now=now)


def text_of(values: dict[str, str]) -> str:
    """给缓存指纹用的稳定拼接。字典顺序不稳，必须排序。"""
    return "\x1f".join(f"{k}={values[k]}" for k in sorted(values))


def _fire_and_forget(coro: Awaitable[object]) -> None:
    """把协程丢到后台跑完，不等它。

    只用于"已经无法 await"的收尾路径（异步生成器的 finally）。
    任务被持有引用直到完成，避免被 GC 提前回收导致记录丢失。
    """
    task = asyncio.ensure_future(coro)
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)


_PENDING: set[asyncio.Future[object]] = set()


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "MAX_INPUT_CHARS",
    "TRANSLATE_MAX_TOKENS",
    "AiError",
    "AiNotConfigured",
    "AiResult",
    "AiService",
    "AiTruncated",
    "ArticleText",
    "ProviderError",
    "service_for",
    "text_of",
    "truncate",
]
