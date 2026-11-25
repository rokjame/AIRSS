"""入库后的两条 AI 管线：向量索引与内容增强。

设计上把它们叫"必备"和"机会"，区别只在能否关掉：

- **向量索引**（必备）：语义搜索、事件聚合、长期关联全靠它。不做的话
  将来补做要对全库重算，是唯一"现在不做以后更贵"的项。只要配了向量
  模型就始终运行。
- **内容增强**（机会）：每篇一次大模型调用，成本随文章量线性增长。
  由 `tagging_enabled` 控制，关掉不影响语义功能。
- **标题翻译**：同样按篇调用，但只翻标题（几十 token）。由
  `auto_translate_titles` 控制。

三条都在**抓取之后**跑，而不是在抓取事务里同步跑。原因是失败语义不同：
抽不到标签不该让文章入库失败，向量服务超时也不该让源被记一次抓取失败。
所以这里是"查缺口"式补跑——`articles_missing_vectors` /
`articles_needing_extraction` / `title_translated IS NULL` 每次自己找出
还没处理的，不依赖任何队列表。这样进程重启、任务中断都不需要恢复逻辑，
最多是同一篇被算两次（缓存会挡住重复的花费）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime

from airss.ai import config as ai_config
from airss.ai import titles
from airss.ai.crypto import SecretBox
from airss.ai.service import AiError, service_for
from airss.search import enrich, index
from airss.store.clock import Clock
from airss.store.db import Database

log = logging.getLogger(__name__)

# 一轮里每类任务的上限。抓取是并发的，一次可能进来几百篇；
# 分轮处理让请求间隙里的抓取不被长时间饿着。
EMBED_LIMIT = 16
# 标签抽取的兜底上限。正常走设置项里的 `tagging_max_per_run`，
# 这里只在配置里填 0（未设置）时生效。
ENRICH_LIMIT = 20
TITLE_LIMIT = titles.TITLE_BATCH_LIMIT


@dataclass(frozen=True)
class PipelineResult:
    embedded: int = 0
    enriched: int = 0
    translated: int = 0
    failed: int = 0
    reason: str = ""


class Pipeline:
    """按需补齐向量、标签与标题译文。

    `run_once` 自带互斥：上一轮还没跑完时直接返回，避免调度巡检重叠时
    同一批文章被两条协程同时处理（向量会重复写，模型调用会重复花钱）。
    """
    def __init__(self, db: Database, box: SecretBox, *, clock: Clock) -> None:
        self.db = db
        self.box = box
        self.clock = clock
        self._lock = asyncio.Lock()
        # 上次真正跑标签抽取的单调时间。巡检每 30 秒来一次，但一次完整抽取
        # 要几十秒到几分钟，而且每篇都是一笔钱——所以按设置项里的间隔节流，
        # 而不是每轮都抓一批。0 表示本进程还没跑过，首轮立即执行。
        self._last_enrich = 0.0

    async def run_once(self) -> PipelineResult:
        if self._lock.locked():
            return PipelineResult(reason="上一轮管线尚未结束")

        async with self._lock:
            cfg = await ai_config.load(self.db, self.box)
            if not cfg.configured:
                # 没配 AI 不是错误：基础阅读功能不依赖它
                return PipelineResult(reason="未配置 AI 服务")

            now = self.clock.now()
            embedded, embed_reason = await self._embed(cfg, now)
            enriched, enrich_reason = await self._enrich(cfg, now)
            translated, title_reason = await self._translate(cfg, now)

            return PipelineResult(
                embedded=embedded,
                enriched=enriched,
                translated=translated,
                reason=embed_reason or enrich_reason or title_reason,
            )

    async def _embed(self, cfg: ai_config.AiConfig, now: datetime) -> tuple[int, str]:
        if not cfg.supports_embeddings:
            # 没配向量模型时语义功能整体不可用，这是配置问题不是故障
            return 0, ""
        try:
            result = await index.embed_pending(
                self.db, config=cfg, box=self.box, now=now, batch_size=EMBED_LIMIT
            )
        except Exception:  # noqa: BLE001 - 索引失败不能拖垮调度循环
            log.exception("向量索引失败")
            return 0, ""
        if result.embedded:
            log.info("补建向量 %d 篇（失败 %d）", result.embedded, result.failed)
        return result.embedded, result.reason

    async def _enrich(self, cfg: ai_config.AiConfig, now: datetime) -> tuple[int, str]:
        if not cfg.tagging_enabled:
            return 0, ""
        # 节流：间隔没到就跳过。判断放在取配置之后、发请求之前，
        # 这样管理员改完间隔下次巡检就生效，不用重启进程。
        interval = max(0, cfg.tagging_interval_minutes) * 60.0
        if interval > 0 and self._last_enrich:
            elapsed = time.monotonic() - self._last_enrich
            if elapsed < interval:
                return 0, ""
        limit = cfg.tagging_max_per_run or ENRICH_LIMIT
        try:
            service = await service_for(self.db, self.box, now=now, config=cfg)
            result = await enrich.enrich_pending(
                self.db, config=cfg, service=service, now=now, limit=limit
            )
        except AiError as exc:
            log.info("内容增强暂停：%s", exc)
            return 0, str(exc)
        except Exception:  # noqa: BLE001
            log.exception("内容增强失败")
            return 0, ""
        # 只有真跑过才更新节流时间：连续失败时下一轮该立刻重试，
        # 而不是被自己的间隔挡住、让积压一直挂着。
        self._last_enrich = time.monotonic()
        if result.processed:
            log.info("抽取标签实体 %d 篇（失败 %d）", result.processed, result.failed)
        return result.processed, result.reason

    async def _translate(self, cfg: ai_config.AiConfig, now: datetime) -> tuple[int, str]:
        if not cfg.auto_translate_titles:
            return 0, ""
        try:
            service = await service_for(self.db, self.box, now=now, config=cfg)
            result = await titles.translate_pending(
                self.db,
                service=service,
                lang=cfg.target_language,
                limit=TITLE_LIMIT,
                now=now,
            )
        except AiError as exc:
            log.info("标题翻译暂停：%s", exc)
            return 0, str(exc)
        except Exception:  # noqa: BLE001
            log.exception("标题翻译失败")
            return 0, ""
        if result.translated:
            log.info("翻译标题 %d 篇（失败 %d）", result.translated, result.failed)
        return result.translated, result.reason


__all__ = ["EMBED_LIMIT", "ENRICH_LIMIT", "TITLE_LIMIT", "Pipeline", "PipelineResult"]
