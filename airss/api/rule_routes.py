"""过滤规则接口。

规则的求值发生在抓取事务里（`airss/reader/rules.py:apply_new_articles_sync`），
这里只负责增删改查与"手动补应用"。补应用单独成一个端点而不是建规则时的
参数，是因为它是破坏性的：一条写错的 rule 能把几千篇标成已读，用户应该
先看到规则、再决定要不要回溯。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from airss.auth.http import CurrentUser
from airss.reader import changes as change_store
from airss.reader import rules as rule_store
from airss.store.clock import Clock, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/rules", tags=["rules"])


class ConditionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    field: str
    operator: str = "contains"
    logic: str = "and"
    negate: bool = False
    values: list[str] = []


class RuleItem(BaseModel):
    id: int
    name: str
    enabled: bool
    position: int
    conditions: list[dict]
    actions: list[str]
    created_at: str
    updated_at: str

    @classmethod
    def from_rule(cls, rule: rule_store.Rule) -> RuleItem:
        return cls(
            id=rule.id,
            name=rule.name,
            enabled=rule.enabled,
            position=rule.position,
            conditions=rule.conditions,
            actions=rule.actions,
            created_at=rule.created_at,
            updated_at=rule.updated_at,
        )


class RuleListResponse(BaseModel):
    rules: list[RuleItem]
    fields: list[str]
    actions: list[str]
    text_operators: list[str]
    date_operators: list[str]


class RuleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    conditions: list[ConditionPayload] = []
    actions: list[str]
    enabled: bool = True
    apply_to_existing: bool = False


class RuleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    conditions: list[ConditionPayload] | None = None
    actions: list[str] | None = None
    enabled: bool | None = None
    position: int | None = None


class RuleResponse(BaseModel):
    rule: RuleItem
    applied: int = 0


class ApplyResponse(BaseModel):
    applied: int


class ReorderRequest(BaseModel):
    rule_ids: list[int]


class OkResponse(BaseModel):
    ok: bool = True


def _ctx(request: Request) -> tuple[Database, Clock]:
    return request.app.state.db, request.app.state.clock


def _bad_request(exc: rule_store.RuleError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("", response_model=RuleListResponse)
async def list_rules(request: Request, user: CurrentUser) -> RuleListResponse:
    db, _clock = _ctx(request)
    rules = await rule_store.list_rules(db, user.id)
    return RuleListResponse(
        rules=[RuleItem.from_rule(rule) for rule in rules],
        fields=list(rule_store.FIELDS),
        actions=list(rule_store.ACTIONS),
        text_operators=list(rule_store.TEXT_OPERATORS),
        date_operators=list(rule_store.DATE_OPERATORS),
    )


@router.post("", response_model=RuleResponse, status_code=201)
async def create_rule(
    payload: RuleCreateRequest, request: Request, user: CurrentUser
) -> RuleResponse:
    db, clock = _ctx(request)
    now_iso = to_iso(clock.now())
    try:
        rule = await rule_store.create_rule(
            db,
            user_id=user.id,
            name=payload.name,
            conditions=[item.model_dump() for item in payload.conditions],
            actions=payload.actions,
            enabled=payload.enabled,
            now_iso=now_iso,
        )
    except rule_store.RuleError as exc:
        raise _bad_request(exc) from exc

    applied = 0
    if payload.apply_to_existing:
        applied = await rule_store.apply_rule_to_history(
            db, user_id=user.id, rule=rule, now_iso=now_iso
        )
        if applied:
            await change_store.bump_user_change_seq(db, user.id)
    return RuleResponse(rule=RuleItem.from_rule(rule), applied=applied)


@router.patch("/{rule_id}", response_model=RuleItem)
async def update_rule(
    rule_id: int, payload: RuleUpdateRequest, request: Request, user: CurrentUser
) -> RuleItem:
    db, clock = _ctx(request)
    try:
        rule = await rule_store.update_rule(
            db,
            user_id=user.id,
            rule_id=rule_id,
            now_iso=to_iso(clock.now()),
            name=payload.name,
            enabled=payload.enabled,
            conditions=(
                None
                if payload.conditions is None
                else [item.model_dump() for item in payload.conditions]
            ),
            actions=payload.actions,
            position=payload.position,
        )
    except rule_store.RuleError as exc:
        raise _bad_request(exc) from exc
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    return RuleItem.from_rule(rule)


@router.delete("/{rule_id}", response_model=OkResponse)
async def delete_rule(rule_id: int, request: Request, user: CurrentUser) -> OkResponse:
    db, _clock = _ctx(request)
    if not await rule_store.delete_rule(db, user_id=user.id, rule_id=rule_id):
        raise HTTPException(status_code=404, detail="规则不存在")
    return OkResponse()


@router.post("/reorder", response_model=OkResponse)
async def reorder(payload: ReorderRequest, request: Request, user: CurrentUser) -> OkResponse:
    db, clock = _ctx(request)
    try:
        await rule_store.reorder(
            db, user_id=user.id, rule_ids=payload.rule_ids, now_iso=to_iso(clock.now())
        )
    except rule_store.RuleError as exc:
        raise _bad_request(exc) from exc
    return OkResponse()


@router.post("/{rule_id}/apply", response_model=ApplyResponse)
async def apply_rule(rule_id: int, request: Request, user: CurrentUser) -> ApplyResponse:
    """把一条已有规则补应用到历史文章上。"""
    db, clock = _ctx(request)
    rule = await rule_store.get_rule(db, user_id=user.id, rule_id=rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    now_iso = to_iso(clock.now())
    applied = await rule_store.apply_rule_to_history(
        db, user_id=user.id, rule=rule, now_iso=now_iso
    )
    if applied:
        await change_store.bump_user_change_seq(db, user.id)
    return ApplyResponse(applied=applied)


@router.post("/apply-all", response_model=ApplyResponse)
async def apply_all(request: Request, user: CurrentUser) -> ApplyResponse:
    """把所有启用的规则依次补应用到历史文章（每条仍只应用到第一条命中为止）。"""
    db, clock = _ctx(request)
    now_iso = to_iso(clock.now())
    total = 0
    for rule in await rule_store.list_rules(db, user.id):
        if not rule.enabled:
            continue
        total += await rule_store.apply_rule_to_history(
            db, user_id=user.id, rule=rule, now_iso=now_iso
        )
    if total:
        await change_store.bump_user_change_seq(db, user.id)
    return ApplyResponse(applied=total)
