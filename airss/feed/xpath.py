"""XPath / CSS 规则抓取。

用 selectolax（底层是 lexbor，比 lxml 快且容错好）做选择，
把普通网页变成条目列表。

设计取舍：只支持 CSS 选择器加一个 `@attr` 后缀，不支持任意 XPath 表达式。
理由：
- CSS 足够覆盖"标题 / 链接 / 时间 / 摘要"四件事
- 任意 XPath 在 lxml 里可以做 `document()` 外部实体引用，是 XXE 入口
- 用户写错时的错误信息可以精确到"哪个字段的选择器匹配不到"
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from airss.feed.model import FeedFormatError, ParsedFeed, RawEntry

log = logging.getLogger(__name__)

REQUIRED_KEYS = ("item", "title", "link")


def parse(body: bytes, base_url: str, config: dict[str, object]) -> ParsedFeed:
    """按 config 里的选择器抽出条目。"""
    missing = [key for key in REQUIRED_KEYS if not config.get(key)]
    if missing:
        raise FeedFormatError(f"XPath 规则缺少必填项：{'、'.join(missing)}")

    item_selector = str(config["item"])
    title_selector = str(config["title"])
    link_selector = str(config["link"])
    date_selector = _optional(config.get("date"))
    summary_selector = _optional(config.get("summary"))

    tree = LexborHTMLParser(body)
    nodes = tree.css(item_selector)
    if not nodes:
        raise FeedFormatError(
            f"页面里没有匹配 `{item_selector}` 的元素，可能是站点结构变了"
        )

    entries: list[RawEntry] = []
    for node in nodes:
        title = _extract(node, title_selector)
        href = _extract(node, link_selector)
        if not title and not href:
            # 单条抽不出来就跳过，不要让整次抓取失败：
            # 广告位之类的东西偶尔会混进条目列表
            continue
        entries.append(
            RawEntry(
                title=title or "",
                url=urljoin(base_url, href) if href else None,
                published_at=_extract_date(_extract(node, date_selector))
                if date_selector
                else None,
                summary=_extract(node, summary_selector) if summary_selector else None,
            )
        )

    if not entries:
        raise FeedFormatError("条目选择器匹配到了元素，但标题与链接都取不到值")

    return ParsedFeed(entries=entries)


def _optional(value: object) -> str | None:
    text = str(value).strip() if value else ""
    return text or None


def _extract(node: LexborNode, selector: str | None) -> str:
    """在节点内按选择器取值。`a@href` 取属性，`@href` 表示取节点自身的属性。"""
    if not selector:
        return ""
    target, _, attribute = selector.partition("@")
    target = target.strip()
    attribute = attribute.strip()

    found = node if target in {"", "self"} else node.css_first(target)
    if found is None:
        return ""
    if attribute:
        return (found.attributes.get(attribute) or "").strip()
    return found.text(strip=True)


def _extract_date(raw: str) -> datetime | None:
    """尽力解析时间。解析不出来就返回 None，由入库层用抓取时刻填充。"""
    text = raw.strip()
    if not text:
        return None

    # datetime 属性通常是 ISO 8601
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    # 备选：RFC 822（英文站点的 `Jan 2, 2026` 也会落进这里）
    try:
        moment = parsedate_to_datetime(text)
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass

    log.debug("无法解析时间字段：%r", text)
    return None
