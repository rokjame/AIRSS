"""AI 阅读辅助接口：摘要、翻译、问答。

降级原则：没配 AI 时返回 200 + `enabled=false`，而不是 4xx。
阅读器的主功能不依赖 AI，前端也不该为"AI 没开"写一套错误分支。

流式接口是例外：流一旦开始就没法改状态码，所以开流前的检查直接 4xx，
开流后的错误发一个 error 事件（见 `api/sse.py`）。
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from airss.ai import cache as ai_cache
from airss.ai import config as ai_config
from airss.ai import service as ai_service
from airss.ai.citations import cited_indices, number_paragraphs
from airss.ai.crypto import SecretBox
from airss.ai.prompts import ARTICLE_QA, TRANSLATE, summary_prompt
from airss.ai.skills import apply_skill_prompt, default_skill_id, get_skill, list_skills
from airss.ai.types import FEATURE_CHAT, FEATURE_SUMMARY, FEATURE_TRANSLATE, ProviderError
from airss.ai.usage import BudgetExceeded
from airss.api.sse import error_event, named_event, stream_response
from airss.auth.http import CurrentUser
from airss.feed import content as feed_content
from airss.reader import articles as article_store
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["ai"])

NOT_CONFIGURED = "本实例还没有配置 AI 服务，管理员可在设置中启用。"


class SummaryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    detailed: bool = False
    refresh: bool = False


class SummaryResponse(BaseModel):
    enabled: bool
    text: str = ""
    model: str = ""
    cached: bool = False
    truncated: bool = False
    reason: str = ""


class TranslateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    target_language: str = ""


class TranslateResponse(BaseModel):
    enabled: bool
    text: str = ""
    model: str = ""
    cached: bool = False
    truncated: bool = False
    reason: str = ""


class Turn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str = "user"
    content: str = ""


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = ""
    # 对话历史由客户端带上：服务端不存会话，也就不会把 A 文章的上下文
    # 串到 B 文章上。前端换文章时直接丢弃历史即可。
    history: list[Turn] = []
    skill: str = ""
    model: str = ""


class Citation(BaseModel):
    index: int
    text: str


class AskResponse(BaseModel):
    enabled: bool
    answer: str = ""
    model: str = ""
    reason: str = ""
    citations: list[Citation] = []


class StatusResponse(BaseModel):
    enabled: bool
    supports_embeddings: bool
    target_language: str
    chat_model: str = ""
    configured_models: list[str] = []


class SkillItem(BaseModel):
    id: str
    name: str
    category: str
    tagline: str
    description: str
    contexts: list[str]
    default_contexts: list[str]
    output_sections: list[str]
    quick_prompts: list[str]
    version: str


class SkillsResponse(BaseModel):
    skills: list[SkillItem]
    default_by_context: dict[str, str]


class AssistantModelsResponse(BaseModel):
    enabled: bool
    current: str = ""
    configured_models: list[str] = []
    gateway_models: list[str] = []
    models: list[str] = []
    source: str = "configured"
    message: str = ""


def _ctx(request: Request) -> tuple[Database, Clock, SecretBox]:
    return request.app.state.db, request.app.state.clock, request.app.state.secret_box


async def _service(db: Database, clock: Clock, box: SecretBox) -> ai_service.AiService:
    return await ai_service.service_for(db, box, now=clock.now())


MAX_HISTORY_TURNS = 12


def _render_history(turns: list[Turn]) -> str:
    """只保留最近若干轮，避免历史把正文挤出上下文窗口。"""
    kept = [turn for turn in turns if turn.content.strip()][-MAX_HISTORY_TURNS:]
    if not kept:
        return "（无）"
    lines = []
    for turn in kept:
        speaker = "用户" if turn.role == "user" else "助手"
        lines.append(f"{speaker}：{turn.content.strip()}")
    return "\n".join(lines)


async def _article_text(
    db: Database, clock: Clock, *, user_id: int, article_id: int
) -> tuple[str, str]:
    """取标题与纯文本正文。读不到正文就按需补抓一次。"""
    # 走 article_for_user 而不是直接按 id 查：可见性与订阅校验在这里
    article = await article_store.article_for_user(db, user_id=user_id, article_id=article_id)
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文章不存在")

    stored = await feed_content.get_content(db, article_id)
    if feed_content.needs_full_text(stored):
        stored = await feed_content.fetch_full_content(db, article_id, now=clock)

    text = ""
    if stored is not None and stored.get("text"):
        text = str(stored["text"])
    elif article.summary:
        # 正文抓不到时退到 RSS 摘要，让用户至少拿到点东西
        text = article.summary

    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="这篇文章没有可用的正文，无法生成内容",
        )
    return article.title, text


@router.get("/status")
async def status_(request: Request, user: CurrentUser) -> StatusResponse:
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    chat_model = service.config.models.for_feature(FEATURE_CHAT) or service.config.models.default
    return StatusResponse(
        enabled=service.configured,
        supports_embeddings=service.config.supports_embeddings,
        target_language=service.config.target_language,
        chat_model=chat_model,
        configured_models=service.config.available_chat_models,
    )


@router.get("/skills")
async def skills_list(user: CurrentUser, context: str = "") -> SkillsResponse:
    """列出助手内置的生产级分析 SKILL 及各上下文默认推荐。"""
    _ = user
    items = [SkillItem(**spec.to_dict()) for spec in list_skills(context)]
    return SkillsResponse(
        skills=items,
        default_by_context={
            ctx: default_skill_id(ctx) for ctx in ("article", "kb", "batch")
        },
    )


@router.get("/models")
async def assistant_models(
    request: Request, user: CurrentUser, refresh: bool = False
) -> AssistantModelsResponse:
    """返回助手可切换的模型列表。默认零网络开销；传 refresh=true 时向网关探测清单。"""
    _ = user
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    cfg = service.config
    configured = cfg.available_chat_models
    current = cfg.models.for_feature(FEATURE_CHAT) or cfg.models.default
    if not service.configured:
        return AssistantModelsResponse(enabled=False, message=NOT_CONFIGURED)

    gateway_models: list[str] = []
    source = "configured"
    message = ""
    if refresh:
        try:
            probe = ai_config.build_provider(cfg, feature=FEATURE_CHAT)
            gateway_models = await probe.list_models()
            source = "gateway"
        except ProviderError as exc:
            message = str(exc)
        except Exception as exc:  # noqa: BLE001 - 上游异常不阻塞已有模型切换
            message = f"获取网关模型清单失败：{exc}"

    merged: list[str] = []
    for name in [*configured, *gateway_models]:
        if name and name not in merged:
            merged.append(name)

    return AssistantModelsResponse(
        enabled=True,
        current=current,
        configured_models=configured,
        gateway_models=gateway_models,
        models=merged,
        source=source,
        message=message,
    )


@router.post("/articles/{article_id}/summary")
async def summarize(
    request: Request, article_id: int, payload: SummaryRequest, user: CurrentUser
) -> SummaryResponse:
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    if not service.configured:
        return SummaryResponse(enabled=False, reason=NOT_CONFIGURED)

    title, body = await _article_text(db, clock, user_id=user.id, article_id=article_id)
    prompt = summary_prompt(payload.detailed)
    trimmed, truncated = ai_service.truncate(body)
    content = ai_service.text_of({"title": title, "body": trimmed})

    if payload.refresh:
        # 用户点"重新生成"往往正是因为不满意上次结果，必须绕过缓存
        await ai_cache.purge_key(
            db,
            ai_cache.cache_key(
                content_hash_value=ai_cache.content_hash(content),
                feature=FEATURE_SUMMARY,
                model=service.config.models.for_feature(FEATURE_SUMMARY),
                prompt_version=prompt.version,
            ),
        )

    try:
        result = await service.run(
            feature=FEATURE_SUMMARY,
            prompt=prompt,
            values={"title": title, "body": trimmed},
            # 指纹含标题：同一段正文被转载改写标题时应分别缓存
            cache_content=content,
        )
    except (BudgetExceeded, ProviderError) as exc:
        return SummaryResponse(enabled=True, reason=str(exc))

    return SummaryResponse(
        enabled=True,
        text=result.text,
        model=result.model,
        cached=result.cached,
        truncated=truncated,
    )


@router.post("/articles/{article_id}/summary/stream")
async def summarize_stream(
    request: Request, article_id: int, user: CurrentUser, detailed: bool = False
):
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    if not service.configured:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)

    title, body = await _article_text(db, clock, user_id=user.id, article_id=article_id)
    trimmed, _ = ai_service.truncate(body)
    prompt = summary_prompt(detailed)

    async def generate():
        try:
            async for piece in service.stream(
                feature=FEATURE_SUMMARY, prompt=prompt, values={"title": title, "body": trimmed}
            ):
                yield piece
        except (BudgetExceeded, ProviderError) as exc:
            yield error_event(str(exc))
        except Exception:  # noqa: BLE001 - 流已开始，只能靠事件传达
            log.exception("流式摘要失败")
            yield error_event("生成摘要时出错，请稍后重试")

    return stream_response(generate())


@router.post("/articles/{article_id}/translate")
async def translate(
    request: Request, article_id: int, payload: TranslateRequest, user: CurrentUser
) -> TranslateResponse:
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    if not service.configured:
        return TranslateResponse(enabled=False, reason=NOT_CONFIGURED)

    title, body = await _article_text(db, clock, user_id=user.id, article_id=article_id)
    _ = title  # 翻译只处理正文，标题由列表侧的标题翻译路径负责
    target = payload.target_language.strip() or service.config.target_language
    trimmed, truncated = ai_service.truncate(body)

    try:
        result = await service.run(
            feature=FEATURE_TRANSLATE,
            prompt=TRANSLATE,
            values={"lang": target, "body": trimmed},
            # 目标语言已进缓存键（cache_key 的 lang 参数），这里只给正文
            cache_content=trimmed,
            max_tokens=ai_service.TRANSLATE_MAX_TOKENS,
            # 语言进缓存键，否则换语言会拿到上一门语言的译文
            lang=target,
        )
    except (BudgetExceeded, ProviderError) as exc:
        return TranslateResponse(enabled=True, reason=str(exc))

    return TranslateResponse(
        enabled=True,
        text=result.text,
        model=result.model,
        cached=result.cached,
        truncated=truncated,
    )


@router.post("/articles/{article_id}/ask")
async def ask(
    request: Request, article_id: int, payload: AskRequest, user: CurrentUser
) -> AskResponse:
    """就单篇文章提问。不走缓存：同一篇文能问出无限种问题。"""
    db, clock, box = _ctx(request)

    # 先校验入参再看配置：空问题无论 AI 开没开都是错的，
    # 早一步拦掉能让前端得到一致的 400 而不是"未启用"
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先输入问题")

    service = await _service(db, clock, box)
    if not service.configured:
        return AskResponse(enabled=False, reason=NOT_CONFIGURED)

    title, body = await _article_text(db, clock, user_id=user.id, article_id=article_id)
    trimmed, _ = ai_service.truncate(body)
    numbered = number_paragraphs(trimmed)
    try:
        _, resolved_model = service.resolve_model(FEATURE_CHAT, model=payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
    prompt = apply_skill_prompt(ARTICLE_QA, payload.skill)

    try:
        result = await service.run(
            feature=FEATURE_CHAT,
            prompt=prompt,
            values={
                "title": title,
                "body": numbered.rendered,
                "history": _render_history(payload.history),
                "question": question,
            },
            cache_content=None,
            model=payload.model,
        )
    except (BudgetExceeded, ProviderError) as exc:
        return AskResponse(enabled=True, reason=str(exc))

    # 把回答里引用的编号翻成正文片段：前端点击即可滚到那段
    citations = [
        Citation(index=index, text=text)
        for index in cited_indices(result.text)
        if (text := numbered.text_of(index)) is not None
    ]
    return AskResponse(
        enabled=True, answer=result.text, model=result.model or resolved_model, citations=citations
    )


@router.post("/articles/{article_id}/ask/stream")
async def ask_stream(
    request: Request, article_id: int, payload: AskRequest, user: CurrentUser
):
    db, clock, box = _ctx(request)
    service = await _service(db, clock, box)
    if not service.configured:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)

    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先输入问题")

    try:
        _, resolved_model = service.resolve_model(FEATURE_CHAT, model=payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    skill_spec = get_skill(payload.skill)
    prompt = apply_skill_prompt(ARTICLE_QA, payload.skill)
    title, body = await _article_text(db, clock, user_id=user.id, article_id=article_id)
    trimmed, _ = ai_service.truncate(body)
    numbered = number_paragraphs(trimmed)

    async def generate():
        yield named_event(
            json.dumps(
                {"model": resolved_model, "skill": skill_spec.id if skill_spec else ""},
                ensure_ascii=False,
            ),
            "meta",
        )
        answer: list[str] = []
        try:
            async for piece in service.stream(
                feature=FEATURE_CHAT,
                prompt=prompt,
                values={
                    "title": title,
                    "body": numbered.rendered,
                    "history": _render_history(payload.history),
                    "question": question,
                },
                model=payload.model,
            ):
                answer.append(piece)
                yield piece
        except (BudgetExceeded, ProviderError) as exc:
            yield error_event(str(exc))
            return
        except Exception:  # noqa: BLE001
            log.exception("流式问答失败")
            yield error_event("回答时出错，请稍后重试")
            return

        # 引用只能在全文生成完之后才能确定：边生成边解析会漏掉后文才
        # 出现的编号。最后补一帧，前端据此显示可跳转的引用。
        citations = [
            {"index": index, "text": text}
            for index in cited_indices("".join(answer))
            if (text := numbered.text_of(index)) is not None
        ]
        if citations:
            yield named_event(json.dumps({"citations": citations}, ensure_ascii=False), "citations")

    return stream_response(generate())


__all__ = ["router"]
