"""抓取结果的统一内部模型。

无论源是 RSS、XPath 还是脚本，进入入库流程前都必须变成这里的结构。
这样入库、去重、计数更新只写一份，新源类型的成本被压在适配器内部。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# 纯文本少于这个长度就按"摘要"对待，不当作正文。
# 中文源的长摘要一般 100~200 字，正文普遍在 600 字以上。
# 判定必须两处一致：解析层决定 content_html 要不要填，入库层决定 source 记什么。
EXCERPT_MAX_CHARS = 600


@dataclass(frozen=True)
class RawEntry:
    """单篇条目。字段可缺失，由入库流程补默认值。"""

    title: str = ""
    url: str | None = None
    # 源自身提供的稳定标识（RSS 的 guid、Atom 的 id）。优先用它算唯一键。
    guid: str | None = None
    published_at: datetime | None = None
    author: str | None = None
    summary: str | None = None
    content_html: str | None = None
    image_url: str | None = None
    audio_url: str | None = None
    video_url: str | None = None


@dataclass(frozen=True)
class ParsedFeed:
    """一次抓取的完整结果。"""

    title: str = ""
    link: str | None = None
    description: str | None = None
    image_url: str | None = None
    entries: list[RawEntry] = field(default_factory=list)


class FeedFormatError(ValueError):
    """内容不是可识别的订阅格式。消息面向用户，可直接展示。"""
