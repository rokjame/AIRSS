"""实例级 AI 配置：一个 JSON 存在 settings 表里，密钥字段单独加密。

为什么不是每项一个 settings key：配置项之间有约束（选了 anthropic 就不能
要求向量模型、换了 provider 就要重填密钥），JSON 一把读写比十几个 key
各自更新更容易保持一致性。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace

from airss.ai.anthropic import AnthropicProvider
from airss.ai.crypto import SecretBox, mask_secret
from airss.ai.openai_compatible import OpenAICompatibleProvider
from airss.ai.types import (
    FEATURE_CHAT,
    FEATURE_EMBEDDING,
    FEATURE_SUMMARY,
    FEATURE_TRANSLATE,
    Provider,
)
from airss.store import settings as settings_store
from airss.store.db import Database

log = logging.getLogger(__name__)

SETTINGS_KEY = "ai_config"

PROVIDER_OPENAI = "openai_compatible"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDERS = (PROVIDER_OPENAI, PROVIDER_ANTHROPIC)

# 用途 → 模型。空表示回落到 default。
MODEL_SLOTS = (FEATURE_SUMMARY, FEATURE_TRANSLATE, FEATURE_CHAT, FEATURE_EMBEDDING)

DEFAULT_BUDGET_MICROS = 10_000_000  # $10/月，够个人实例用，也能挡住失控的循环

# 每篇标签抽取是一次完整的对话请求（约 800~1200 token）。一天几千篇全打一遍
# 既不划算也没必要——标签只是列表里的筛选项，晚一点补上不影响阅读。
# 所以默认按「每 60 分钟最多 20 篇」限速，一天上限约 480 篇。
DEFAULT_TAGGING_INTERVAL_MINUTES = 60
DEFAULT_TAGGING_MAX_PER_RUN = 20


@dataclass(frozen=True)
class ModelSettings:
    default: str = ""
    summary: str = ""
    translate: str = ""
    chat: str = ""
    embedding: str = ""

    def for_feature(self, feature: str) -> str:
        # 没单独配就用 default。embedding 不回落：拿对话模型去算向量必然失败
        if feature == FEATURE_EMBEDDING:
            return self.embedding
        return getattr(self, feature, "") or self.default

    def to_dict(self) -> dict[str, str]:
        return {
            "default": self.default,
            "summary": self.summary,
            "translate": self.translate,
            "chat": self.chat,
            "embedding": self.embedding,
        }

    @classmethod
    def from_dict(cls, raw: object) -> ModelSettings:
        if not isinstance(raw, dict):
            return cls()
        return cls(**{key: str(raw.get(key) or "") for key in cls().to_dict()})


@dataclass(frozen=True)
class AiConfig:
    """一份完整的实例级 AI 配置。`api_key` 在内存中是明文。"""

    provider: str = PROVIDER_OPENAI
    base_url: str = ""
    api_key: str = ""
    models: ModelSettings = field(default_factory=ModelSettings)
    auto_translate_titles: bool = False
    target_language: str = "简体中文"
    monthly_budget_micros: int = DEFAULT_BUDGET_MICROS
    tagging_enabled: bool = False
    # 标签抽取的限速。0 表示不限（每轮巡检都跑 / 不设每日上限）。
    tagging_interval_minutes: int = DEFAULT_TAGGING_INTERVAL_MINUTES
    tagging_max_per_run: int = DEFAULT_TAGGING_MAX_PER_RUN
    tagging_daily_limit: int = 0

    @property
    def configured(self) -> bool:
        """能不能真的发请求。缺密钥不一定致命（本地网关常常不需要）。"""
        return bool(self.base_url.strip() and self.models.default.strip())

    @property
    def supports_embeddings(self) -> bool:
        return bool(self.models.embedding.strip()) and self.provider != PROVIDER_ANTHROPIC

    @property
    def available_chat_models(self) -> list[str]:
        """按优先级返回去重后的非向量模型列表，供助手前端快速切换。"""
        candidates = (
            self.models.chat,
            self.models.default,
            self.models.summary,
            self.models.translate,
        )
        seen: list[str] = []
        for raw in candidates:
            name = raw.strip()
            if name and name not in seen:
                seen.append(name)
        return seen

    def public_dict(self) -> dict[str, object]:
        """给界面看的形态：密钥只给掩码。"""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "api_key": mask_secret(self.api_key),
            "api_key_set": bool(self.api_key),
            "models": self.models.to_dict(),
            "auto_translate_titles": self.auto_translate_titles,
            "target_language": self.target_language,
            "monthly_budget_micros": self.monthly_budget_micros,
            "tagging_enabled": self.tagging_enabled,
            "tagging_interval_minutes": self.tagging_interval_minutes,
            "tagging_max_per_run": self.tagging_max_per_run,
            "tagging_daily_limit": self.tagging_daily_limit,
            "configured": self.configured,
            "supports_embeddings": self.supports_embeddings,
        }

    def with_updates(self, updates: dict[str, object]) -> AiConfig:
        """按请求体打补丁。密钥留空表示"不改"，避免掩码回传后把真钥覆盖成星号。"""
        provider = str(updates.get("provider") or self.provider)
        if provider not in PROVIDERS:
            provider = self.provider

        models = self.models
        if isinstance(updates.get("models"), dict):
            raw = updates["models"]
            assert isinstance(raw, dict)
            models = replace(models, **{k: str(v or "") for k, v in raw.items() if k in models.to_dict()})

        api_key = self.api_key
        # 前端把掩码原样传回来时不能当成新密钥
        incoming_key = updates.get("api_key")
        if isinstance(incoming_key, str) and incoming_key and "*" not in incoming_key:
            api_key = incoming_key
        elif updates.get("clear_api_key") is True:
            api_key = ""

        return replace(
            self,
            provider=provider,
            base_url=str(updates.get("base_url") or self.base_url).strip(),
            api_key=api_key,
            models=models,
            auto_translate_titles=_as_bool(
                updates.get("auto_translate_titles"), self.auto_translate_titles
            ),
            target_language=str(updates.get("target_language") or self.target_language),
            monthly_budget_micros=_as_int(
                updates.get("monthly_budget_micros"), self.monthly_budget_micros
            ),
            tagging_enabled=_as_bool(updates.get("tagging_enabled"), self.tagging_enabled),
            tagging_interval_minutes=_as_int(
                updates.get("tagging_interval_minutes"), self.tagging_interval_minutes
            ),
            tagging_max_per_run=_as_int(
                updates.get("tagging_max_per_run"), self.tagging_max_per_run
            ),
            tagging_daily_limit=_as_int(
                updates.get("tagging_daily_limit"), self.tagging_daily_limit
            ),
        )


def _as_bool(raw: object, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(raw: object, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, str)):
        try:
            value = int(raw)
        except ValueError:
            return default
        return max(0, value)
    return default


def _to_json(config: AiConfig, box: SecretBox) -> str:
    payload = config.public_dict()
    # public_dict 里的掩码不能落库，换成密文
    payload["api_key"] = box.encrypt(config.api_key)
    payload.pop("api_key_set", None)
    payload.pop("configured", None)
    payload.pop("supports_embeddings", None)
    return json.dumps(payload, ensure_ascii=False)


def _from_json(raw: str, box: SecretBox) -> AiConfig:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("AI 配置不是合法 JSON，按未配置处理")
        return AiConfig()
    if not isinstance(data, dict):
        return AiConfig()

    provider = str(data.get("provider") or PROVIDER_OPENAI)
    if provider not in PROVIDERS:
        provider = PROVIDER_OPENAI

    return AiConfig(
        provider=provider,
        base_url=str(data.get("base_url") or ""),
        api_key=box.decrypt(str(data.get("api_key") or "")),
        models=ModelSettings.from_dict(data.get("models")),
        auto_translate_titles=bool(data.get("auto_translate_titles")),
        target_language=str(data.get("target_language") or "简体中文"),
        monthly_budget_micros=_as_int(
            data.get("monthly_budget_micros"), DEFAULT_BUDGET_MICROS
        ),
        tagging_enabled=bool(data.get("tagging_enabled")),
        tagging_interval_minutes=_as_int(
            data.get("tagging_interval_minutes"), DEFAULT_TAGGING_INTERVAL_MINUTES
        ),
        tagging_max_per_run=_as_int(
            data.get("tagging_max_per_run"), DEFAULT_TAGGING_MAX_PER_RUN
        ),
        tagging_daily_limit=_as_int(data.get("tagging_daily_limit"), 0),
    )


async def load(db: Database, box: SecretBox) -> AiConfig:
    raw = await settings_store.get(db, SETTINGS_KEY)
    if not raw:
        return AiConfig()
    return _from_json(raw, box)


async def save(db: Database, box: SecretBox, config: AiConfig) -> None:
    await settings_store.set_value(db, SETTINGS_KEY, _to_json(config, box))


def build_provider(
    config: AiConfig, *, feature: str = "", client: object = None
) -> Provider:
    """按配置造一个服务商实例。

    每次调用新建而不缓存：配置随时会被管理员改，缓存住就得处理失效。
    真正的连接复用交给 httpx.AsyncClient 生命周期，这里只造轻量对象。
    """
    model = config.models.for_feature(feature) if feature else config.models.default
    if config.provider == PROVIDER_ANTHROPIC:
        return AnthropicProvider(
            base_url=config.base_url,
            api_key=config.api_key,
            model=model,
            client=client,  # type: ignore[arg-type]
        )
    return OpenAICompatibleProvider(
        base_url=config.base_url,
        api_key=config.api_key,
        model=model,
        embedding_model=config.models.embedding,
        client=client,  # type: ignore[arg-type]
    )


__all__ = [
    "DEFAULT_BUDGET_MICROS",
    "DEFAULT_TAGGING_INTERVAL_MINUTES",
    "DEFAULT_TAGGING_MAX_PER_RUN",
    "MODEL_SLOTS",
    "PROVIDERS",
    "PROVIDER_ANTHROPIC",
    "PROVIDER_OPENAI",
    "SETTINGS_KEY",
    "AiConfig",
    "ModelSettings",
    "build_provider",
    "load",
    "save",
]
