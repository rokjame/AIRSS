"""AI 配置与用量接口。配置只给管理员，用量也给管理员。"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, ConfigDict

from airss.ai import cache as ai_cache
from airss.ai import config as ai_config
from airss.ai import titles as ai_titles
from airss.ai import usage as ai_usage
from airss.ai.crypto import SecretBox, mask_secret
from airss.ai.types import ProviderError
from airss.auth.http import AdminUser
from airss.kb import search as kb_search
from airss.search import enrich
from airss.search import index as search_index
from airss.search import vectors as search_vectors
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/ai", tags=["ai-admin"])


class ModelSettingsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    default: str = ""
    summary: str = ""
    translate: str = ""
    chat: str = ""
    embedding: str = ""


class AiConfigPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    clear_api_key: bool = False
    models: ModelSettingsPayload = ModelSettingsPayload()
    auto_translate_titles: bool | None = None
    target_language: str = ""
    monthly_budget_micros: int | None = None
    tagging_enabled: bool | None = None
    tagging_interval_minutes: int | None = None
    tagging_max_per_run: int | None = None
    tagging_daily_limit: int | None = None


class AiConfigResponse(BaseModel):
    provider: str
    base_url: str
    api_key: str
    api_key_set: bool
    models: dict[str, str]
    auto_translate_titles: bool
    target_language: str
    monthly_budget_micros: int
    tagging_enabled: bool
    tagging_interval_minutes: int
    tagging_max_per_run: int
    tagging_daily_limit: int
    tagging_pending: int
    configured: bool
    supports_embeddings: bool


class TestResponse(BaseModel):
    ok: bool
    model: str = ""
    message: str = ""


class ModelsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


class TestPayload(ModelsPayload):
    model: str | None = None


class ModelsResponse(BaseModel):
    ok: bool
    models: list[str] = []
    message: str = ""


class UsageFeature(BaseModel):
    feature: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_micros: int


class UsageResponse(BaseModel):
    month_spent_micros: int
    limit_micros: int
    features: list[UsageFeature]
    days: list[dict[str, object]]


def _ctx(request: Request) -> tuple[Database, Clock, SecretBox]:
    return request.app.state.db, request.app.state.clock, request.app.state.secret_box


def _to_response(cfg: ai_config.AiConfig, *, tagging_pending: int = 0) -> AiConfigResponse:
    # 直接用对象而不是 public_dict：那里返回 dict[str, object]，
    # 取出来每个字段都要再断言一次类型
    return AiConfigResponse(
        provider=cfg.provider,
        base_url=cfg.base_url,
        api_key=mask_secret(cfg.api_key),
        api_key_set=bool(cfg.api_key),
        models=cfg.models.to_dict(),
        auto_translate_titles=cfg.auto_translate_titles,
        target_language=cfg.target_language,
        monthly_budget_micros=cfg.monthly_budget_micros,
        tagging_enabled=cfg.tagging_enabled,
        tagging_interval_minutes=cfg.tagging_interval_minutes,
        tagging_max_per_run=cfg.tagging_max_per_run,
        tagging_daily_limit=cfg.tagging_daily_limit,
        tagging_pending=tagging_pending,
        configured=cfg.configured,
        supports_embeddings=cfg.supports_embeddings,
    )


@router.get("/config")
async def get_config(request: Request, admin: AdminUser) -> AiConfigResponse:
    db, _, box = _ctx(request)
    cfg = await ai_config.load(db, box)
    # 积压量给设置页显示"按当前速度还要跑多久"，省得用户自己去翻库
    return _to_response(cfg, tagging_pending=await enrich.count_pending(db))


@router.put("/config")
async def put_config(
    request: Request, payload: AiConfigPayload, admin: AdminUser
) -> AiConfigResponse:
    db, _, box = _ctx(request)
    current = await ai_config.load(db, box)

    updates: dict[str, object] = payload.model_dump(exclude_none=True)
    # 空字符串的 base_url / provider 不能覆盖已有值（前端表单可能只提交改动项）
    if not str(updates.get("base_url") or ""):
        updates.pop("base_url", None)
    if not str(updates.get("provider") or ""):
        updates.pop("provider", None)
    if not str(updates.get("target_language") or ""):
        updates.pop("target_language", None)
    # models 同理：只改预算时前端不会带 models，pydantic 会补一个全空的默认值。
    # 若原样合并，四个模型槽位会被清空，接着被判成"换了向量模型"而清库重建索引。
    models = updates.get("models")
    if isinstance(models, dict) and not any(str(value or "").strip() for value in models.values()):
        updates.pop("models", None)

    updated = current.with_updates(updates)
    await ai_config.save(db, box, updated)

    # 换向量模型必须立刻让旧向量失效：不同模型的向量维度与语义空间都不同，
    # 混在一起检索要么直接报维度不符、要么给出毫无意义的相似度。
    # 清掉之后由入库管线按新模型逐步补建（`articles_missing_vectors` 会选中它们）。
    old_model = current.models.embedding.strip()
    new_model = updated.models.embedding.strip()
    if old_model != new_model:
        removed = await search_index.switch_model(db, new_model=new_model)
        chunks = await kb_search.invalidate_chunks(db, keep_model=new_model)
        log.info(
            "向量模型由 %s 切换为 %s：清掉文章向量 %d 条、知识库片段向量 %d 条",
            old_model or "（未配置）",
            new_model or "（未配置）",
            removed,
            chunks,
        )

    # 换目标语言时旧译文要作废，否则列表会一直显示旧语言的标题
    if current.target_language != updated.target_language:
        reset = await ai_titles.reset_translations(db)
        log.info("目标语言改为 %s，清空 %d 条旧标题译文", updated.target_language, reset)

    log.info("AI 配置已更新（provider=%s, configured=%s）", updated.provider, updated.configured)
    return _to_response(updated, tagging_pending=await enrich.count_pending(db))


def _resolve_probe_config(
    cfg: ai_config.AiConfig, payload: ModelsPayload | None
) -> ai_config.AiConfig:
    """将表单里未保存的字段叠加到已存配置上，用于模型列表获取与连通性测试。"""
    if payload is None:
        return cfg

    raw_provider = payload.provider.strip() if payload.provider is not None else ""
    provider = raw_provider if raw_provider in ai_config.PROVIDERS else cfg.provider
    base_url = payload.base_url.strip() if payload.base_url is not None else cfg.base_url

    if payload.clear_api_key:
        api_key = ""
    else:
        # 空密钥沿用库里的；传掩码说明前端没改，同样用库里的真钥
        raw_key = (payload.api_key or "").strip()
        api_key = cfg.api_key if (not raw_key or "*" in raw_key) else raw_key

    models = cfg.models
    if isinstance(payload, TestPayload) and payload.model is not None:
        models = replace(cfg.models, default=payload.model.strip())

    return ai_config.AiConfig(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        models=models,
    )


@router.post("/test")
async def test_config(
    request: Request, admin: AdminUser, payload: TestPayload | None = None
) -> TestResponse:
    """连通性测试。失败返回 200 + ok=false：

    这是"检查配置"而不是"执行操作"，4xx/5xx 会让前端把结果当请求错误处理，
    拿不到我们要展示的具体原因。支持传入未保存的表单参数即时验证。
    """
    db, clock, box = _ctx(request)
    cfg = _resolve_probe_config(await ai_config.load(db, box), payload)
    if not cfg.configured:
        return TestResponse(ok=False, message="还没有填写服务地址与模型名称")

    provider = ai_config.build_provider(cfg)
    try:
        model = await provider.check()  # type: ignore[attr-defined]
    except ProviderError as exc:
        return TestResponse(ok=False, message=str(exc))
    except Exception as exc:  # noqa: BLE001 - 任何上游异常都要变成可读结果
        log.warning("AI 连通性测试异常", exc_info=True)
        return TestResponse(ok=False, message=f"测试失败：{exc}")

    # 测试请求本身也产生用量，记上，否则管理员反复点测试会漏账
    await ai_usage.record(
        db,
        feature="test",
        model=model,
        usage=ai_usage.estimate_usage("ok", max_output_tokens=5),
        now=clock.now(),
    )
    return TestResponse(ok=True, model=model, message="连接正常")


@router.post("/models")
async def list_models(
    request: Request, payload: ModelsPayload, admin: AdminUser
) -> ModelsResponse:
    """拉上游模型清单，给设置页的模型下拉用。

    允许传未保存的表单值：管理员改完地址想先看一眼有哪些模型，
    这时还没点保存，库里仍是旧配置。未传的字段回落到已存配置。
    """
    db, _, box = _ctx(request)
    probe_cfg = _resolve_probe_config(await ai_config.load(db, box), payload)

    if not probe_cfg.base_url:
        return ModelsResponse(ok=False, message="请先填写 API 接口服务地址")

    probe = ai_config.build_provider(probe_cfg)
    try:
        models = await probe.list_models()  # type: ignore[attr-defined]
    except ProviderError as exc:
        return ModelsResponse(ok=False, message=str(exc))
    except Exception as exc:  # noqa: BLE001 - 上游任何异常都变成可读结果
        log.warning("获取模型清单异常", exc_info=True)
        return ModelsResponse(ok=False, message=f"获取失败：{exc}")

    return ModelsResponse(ok=True, models=models)


@router.get("/usage")
async def get_usage(request: Request, admin: AdminUser, days: int = 30) -> UsageResponse:
    db, clock, box = _ctx(request)
    cfg = await ai_config.load(db, box)
    now: datetime = clock.now()
    since = (now - timedelta(days=max(1, min(days, 365)))).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    features = await ai_usage.summarize_by_feature(db, since=since, until=now)
    daily = await ai_usage.summarize_by_day(db, since=since, until=now)
    return UsageResponse(
        month_spent_micros=await ai_usage.month_spent(db, now=now),
        limit_micros=cfg.monthly_budget_micros,
        features=[
            UsageFeature(
                feature=item.feature,
                calls=item.calls,
                input_tokens=item.input_tokens,
                output_tokens=item.output_tokens,
                cost_micros=item.cost_micros,
            )
            for item in features
        ],
        days=[{"day": day, "calls": calls, "cost_micros": cost} for day, calls, cost in daily],
    )


@router.delete("/cache", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cache(request: Request, admin: AdminUser, feature: str = "") -> None:
    """清缓存。换模型或改了提示词但没升版本号时的手动补救。"""
    db, _, _ = _ctx(request)
    removed = await ai_cache.purge_feature(db, feature) if feature else await ai_cache.purge_all(db)
    log.info("清理 AI 缓存 %d 条（feature=%s）", removed, feature or "全部")


class ReindexResponse(BaseModel):
    embedded: int = 0
    failed: int = 0
    pending: int = 0
    reason: str = ""


@router.post("/reindex")
async def reindex(request: Request, admin: AdminUser, batch: int = 200) -> ReindexResponse:
    """手工补建文章向量。

    正常路径不需要它——调度器每轮都会补缺。它的用处是换完模型后不想等
    下一轮巡检、或者把历史积压一次性补齐。`pending` 返回仍未处理的数量，
    超过 `batch` 时前端可以再点一次继续。
    """
    db, clock, box = _ctx(request)
    cfg = await ai_config.load(db, box)
    if not cfg.supports_embeddings:
        return ReindexResponse(reason="未配置向量模型，无法重建索引")

    size = max(1, min(batch, 1000))
    result = await search_index.embed_pending(
        db, config=cfg, box=box, now=clock.now(), batch_size=size
    )
    left = await search_vectors.count_missing(db, model=cfg.models.embedding)
    log.info("手工重建向量：本次 %d 条，失败 %d，剩余 %d", result.embedded, result.failed, left)
    return ReindexResponse(
        embedded=result.embedded,
        failed=result.failed,
        pending=left,
        reason=result.reason,
    )
