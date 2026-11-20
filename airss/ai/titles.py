"""标题自动翻译。

只翻标题，不翻正文——正文按需由用户触发。理由是成本：标题每篇几十
个 token，正文动辄几千；自动翻正文等于把整库文章都过一遍模型。

译文写进 `articles.title_translated`，原文永远留在 `title`。这样：
- 用户能切回原文（源站给的数据不被改动）
- 翻译失败或没开自动翻译时，列表照常有标题可显示
- 目标语言改变时把全库译文清空重译，不需要额外的语言列
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from airss.ai.prompts import TRANSLATE
from airss.ai.service import AiError, AiService
from airss.ai.types import FEATURE_TRANSLATE
from airss.store.db import Database

log = logging.getLogger(__name__)

# 一次巡检翻多少条。标题很短，批次大一点不会把预算顶爆，
# 但也别一次几百条——失败时重试的代价随批量线性增长。
TITLE_BATCH_LIMIT = 20
TITLE_MAX_TOKENS = 200
# 连续这么多次失败就认为上游有问题，本轮不再继续。
TITLE_MAX_CONSECUTIVE_FAILURES = 3

_CJK = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff]")
_LATIN = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class TitleResult:
    translated: int = 0
    failed: int = 0
    skipped: int = 0
    reason: str = ""


def _targets_chinese(lang: str) -> bool:
    lowered = lang.strip().lower()
    return "中" in lang or "chinese" in lowered or lowered in {"zh", "zh-cn", "zh-hans"}


def looks_already_translated(title: str, lang: str) -> bool:
    """粗判标题是否已经是目标语言。

    只处理"明显是中文"这一种最常见情况：目标中文而标题全是拉丁字母，
    才值得翻。反过来（目标英文、标题是中文）不做判断——中文标题需要
    翻译，英文标题可能本来就不必翻，多翻一次的代价远小于漏翻。
    """
    text = title.strip()
    if not text:
        return True
    if _targets_chinese(lang):
        return bool(_CJK.search(text)) or not _LATIN.search(text)
    return False


async def pending_title_ids(db: Database, *, limit: int = TITLE_BATCH_LIMIT) -> list[int]:
    rows = await db.fetch_all(
        """
        SELECT id FROM articles
        WHERE title_translated IS NULL AND TRIM(title) <> ''
        ORDER BY published_at DESC, id DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [int(row["id"]) for row in rows]


async def _title_of(db: Database, article_id: int) -> str | None:
    row = await db.fetch_one("SELECT title FROM articles WHERE id = ?", (article_id,))
    if row is None:
        return None
    title = str(row["title"] or "").strip()
    return title or None


async def save_translation(db: Database, *, article_id: int, text: str) -> None:
    await db.execute(
        "UPDATE articles SET title_translated = ? WHERE id = ?", (text, article_id)
    )


async def translate_one(
    db: Database, *, service: AiService, article_id: int, lang: str
) -> str | None:
    """翻一条。失败返回 None，且**不写库**——下次巡检会重试。"""
    title = await _title_of(db, article_id)
    if title is None:
        return None
    try:
        result = await service.run(
            feature=FEATURE_TRANSLATE,
            prompt=TRANSLATE,
            values={"lang": lang, "body": title},
            # 标题进内容指纹：源站改了标题就得重翻
            cache_content=title,
            max_tokens=TITLE_MAX_TOKENS,
            lang=lang,
        )
    except AiError as exc:
        log.warning("标题翻译失败（文章 %d）：%s", article_id, exc)
        return None
    except Exception:  # noqa: BLE001 - 一条失败不该中断整批
        log.exception("标题翻译出现意外错误（文章 %d）", article_id)
        return None

    text = result.text.strip()
    if not text:
        return None
    await save_translation(db, article_id=article_id, text=text)
    return text


async def translate_pending(
    db: Database,
    *,
    service: AiService,
    lang: str,
    limit: int = TITLE_BATCH_LIMIT,
    now: datetime | None = None,
) -> TitleResult:
    """给还没译过的标题补译文。

    `looks_already_translated` 命中的直接写入与原文相同的文本：
    这样它不会再进入待翻队列，而列表显示的内容也不变。
    """
    _ = now  # 时间戳由文章本身的 published_at 决定，这里不需要
    if not service.configured:
        return TitleResult(reason="未配置 AI 服务")
    target = lang.strip() or service.config.target_language
    if not target:
        return TitleResult(reason="未设置目标语言")

    ids = await pending_title_ids(db, limit=limit)
    if not ids:
        return TitleResult()

    translated = 0
    failed = 0
    skipped = 0
    streak = 0
    for article_id in ids:
        title = await _title_of(db, article_id)
        if title is None:
            skipped += 1
            continue
        if looks_already_translated(title, target):
            # 标记为"已处理"，避免每轮都被选中
            await save_translation(db, article_id=article_id, text=title)
            skipped += 1
            continue
        if (
            await translate_one(db, service=service, article_id=article_id, lang=target)
            is None
        ):
            failed += 1
            streak += 1
            # 连续失败通常是上游或预算问题，继续只会把剩下的一次性烧完。
            # 计"连续"而不是累计：中间成功过就说明服务是通的，不该提前收工。
            if streak >= TITLE_MAX_CONSECUTIVE_FAILURES:
                log.info("标题翻译连续失败 %d 次，本轮停止", streak)
                break
            continue
        streak = 0
        translated += 1

    return TitleResult(translated=translated, failed=failed, skipped=skipped)


def _reset_sync(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "UPDATE articles SET title_translated = NULL WHERE title_translated IS NOT NULL"
    )
    return max(0, cursor.rowcount)


async def reset_translations(db: Database) -> int:
    """换目标语言时清空全部译文，让下一轮按新语言重译。"""
    return await db.run_write(_reset_sync)


__all__ = [
    "TITLE_BATCH_LIMIT",
    "TITLE_MAX_CONSECUTIVE_FAILURES",
    "TITLE_MAX_TOKENS",
    "TitleResult",
    "looks_already_translated",
    "pending_title_ids",
    "reset_translations",
    "save_translation",
    "translate_one",
    "translate_pending",
]
