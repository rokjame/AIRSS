"""文章唯一标识。

目标：同一篇物理文章在任何一次抓取里都算出同一个 ID，且不同文章不撞。

优先级（与 design.md 决策 6 一致）：
1. 源提供的 guid / atom:id —— 最可靠，源作者已经保证了唯一性
2. 规范化后的链接 —— 次优；很多源不给 guid
3. `(feed_id, 标题, 发布时间)` 的哈希 —— 兜底，两者都缺失时

第 3 种有明显缺陷：标题改了、时间被源方修正，就会算出一篇"新文章"。
但比"每刷新一次就多一篇文章"好，而且这类源本来就少见。
"""

from __future__ import annotations

import hashlib

from airss.feed.urls import URLError, normalize_url

# 不同来源的 ID 可能字面相同（都叫 "12345"），加前缀避免跨源撞车
PREFIX_GUID = "guid:"
PREFIX_URL = "url:"
PREFIX_HASH = "hash:"


def article_unique_id(
    *,
    feed_id: int,
    guid: str | None,
    url: str | None,
    title: str,
    published_at: str | None,
) -> str:
    """计算稳定唯一标识。传入的 published_at 是 ISO 字符串，可能是 None。"""
    cleaned_guid = (guid or "").strip()
    if cleaned_guid:
        # guid 里可能含任意字符，但只用于比较，不参与拼接展示。
        # 截断防止异常长的 guid 拖慢索引。
        return PREFIX_GUID + cleaned_guid[:512]

    cleaned_url = (url or "").strip()
    if cleaned_url:
        try:
            return PREFIX_URL + normalize_url(cleaned_url)
        except URLError:
            # 链接不规范但仍是这篇的标识线索，退回原文
            return PREFIX_URL + cleaned_url[:512]

    # 兜底：标题 + 时间 + 源。三者都相同才认为是同一篇。
    basis = f"{feed_id}\x1f{title.strip()}\x1f{published_at or ''}"
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()
    return PREFIX_HASH + digest[:40]
