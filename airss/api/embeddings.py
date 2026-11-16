"""向量服务的公共准备逻辑。

检索、知识库、收藏入库三条路径都要"读配置 → 判断能否做向量 →
构造 provider"。放在一处，是为了让三处的降级行为始终一致：
拿不到 provider 时返回 None，调用方据此返回 `enabled=false`，
而不是各自抛不同形状的异常。
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, status

from airss.ai import config as ai_config
from airss.ai.crypto import SecretBox
from airss.ai.types import FEATURE_EMBEDDING
from airss.store.db import Database

log = logging.getLogger(__name__)


async def embedding_setup(
    db: Database, box: SecretBox
) -> tuple[ai_config.AiConfig, object | None]:
    """返回配置与可用的 provider。

    每次都重读配置：管理员可能刚在设置页改完模型，缓存住就得处理失效。
    """
    cfg = await ai_config.load(db, box)
    if not cfg.supports_embeddings:
        return cfg, None
    try:
        return cfg, ai_config.build_provider(cfg, feature=FEATURE_EMBEDDING)
    except Exception:  # noqa: BLE001 - 配置写坏了也不该让接口 500
        log.exception("构造向量服务失败")
        return cfg, None


async def query_vector(provider: object, query: str) -> list[float]:
    vectors_out = await provider.embed([query])  # type: ignore[attr-defined]
    if not vectors_out:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="向量服务没有返回结果"
        )
    return vectors_out[0]


__all__ = ["embedding_setup", "query_vector"]
