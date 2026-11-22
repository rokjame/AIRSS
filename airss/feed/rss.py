"""RSS / Atom 解析。

用 feedparser：它把 RSS 0.9x/1.0/2.0、Atom 0.3/1.0、RDF 的差异抹平了，
自己写会掉进"某种方言的某个字段放在哪"的无底洞。

这里只负责两件事：
1. 把 feedparser 的结构映射到内部 RawEntry
2. 识别"这根本不是订阅源"的情况并给出可读错误
"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import feedparser  # type: ignore[import-untyped]

from airss.feed.model import EXCERPT_MAX_CHARS, FeedFormatError, ParsedFeed, RawEntry
from airss.feed.titles import clean_feed_title, derive_title, has_meaningful_text

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_MAX_SUMMARY_CHARS = 2000


def parse(data: bytes, *, etag: str | None = None, modified: str | None = None) -> ParsedFeed:
    """解析订阅源字节流。没有任何条目且不是 feed 时抛 FeedFormatError。"""
    parsed = feedparser.parse(data, etag=etag, modified=modified)

    # feedparser 不抛异常，错误塞在 bozo 里。但 bozo 只表示"XML 不完美"，
    # 大量真实源都有这个问题，仍然可以解析，所以只在"没有版本号也没有条目"
    # 时才算失败——普通 HTML 页面解析出来就是 feed={'summary': ...}、version=''。
    version = parsed.get("version") or ""
    if not parsed.get("entries") and not version:
        raise FeedFormatError(
            "响应不是可识别的 RSS/Atom 内容。如果这是网页，请改用 XPath 规则抓取。"
        )

    if parsed.get("bozo") and parsed.get("bozo_exception"):
        log.debug("源存在 XML 瑕疵但仍解析成功：%s", parsed["bozo_exception"])

    feed = parsed.get("feed") or {}
    return ParsedFeed(
        title=clean_feed_title(_text(feed.get("title")), _feed_author(feed)),
        link=_text(feed.get("link")) or None,
        description=_text(feed.get("subtitle") or feed.get("description")) or None,
        image_url=_feed_image(feed),
        entries=[_entry(item) for item in parsed.get("entries", [])],
    )


def _entry(item: dict) -> RawEntry:
    content_html = _content_html(item)
    summary = _summary(item)
    return RawEntry(
        title=_entry_title(item, summary, content_html),
        url=_text(item.get("link")) or None,
        guid=_text(item.get("id")) or _text(item.get("guid")) or None,
        published_at=_published(item),
        author=_text(item.get("author")) or None,
        summary=summary,
        content_html=content_html,
        image_url=_entry_image(item, content_html),
        audio_url=_enclosure_url(item, "audio"),
        video_url=_enclosure_url(item, "video"),
    )


def _entry_title(item: dict, summary: str | None, content_html: str | None) -> str:
    """标题只剩表情和话题标签时，从摘要里找一句能当标题的话。

    Telegram 频道常把「🖼 #News」这类分类标记填进 title，真正的新闻标题
    在正文第一句。这不是某个源的特殊写法——任何源只要交出这种标题都应该被
    修正，所以判断只看标题文本本身，不认域名。
    """
    raw = _text(item.get("title"))
    if has_meaningful_text(raw):
        return raw
    for candidate in (summary, _plain_text(content_html)):
        derived = derive_title(candidate or "")
        if derived:
            return derived
    # 摘要也推不出来（纯图片帖、空帖）就把原标题留着，
    # 至少还能看出这是一条带表情的消息，比留空好。
    return raw


def _plain_text(raw: str | None) -> str:
    if not raw:
        return ""
    return html.unescape(_TAG_RE.sub(" ", str(raw))).strip()


def _text(value: object) -> str:
    if value is None:
        return ""
    return html.unescape(str(value)).strip()


def _published(item: dict) -> datetime | None:
    """取发布时间。优先结构化字段，退回解析字符串。

    只认能带时区信息的路径；拿不到就返回 None，由入库层用抓取时刻填充，
    并标记为"非精确时间"，避免每次刷新都把这篇文章顶到最前。
    """
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        raw_struct = item.get(key)
        if not raw_struct:
            continue
        try:
            year, month, day, hour, minute, second = raw_struct[:6]
            return datetime(
                int(year), int(month), int(day), int(hour), int(minute), int(second),
                tzinfo=timezone.utc,
            )
        except (TypeError, ValueError):
            continue

    for key in ("published", "updated", "created"):
        raw = item.get(key)
        if not raw:
            continue
        try:
            moment = parsedate_to_datetime(str(raw))
        except (TypeError, ValueError):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    return None


def _content_html(item: dict) -> str | None:
    """只有源真的给了正文才返回。

    以前这里没拿到 content 就回退到 summary，于是 RSS 的摘要被当成"正文"
    落库（source='feed'），补抓逻辑和前端都以为这篇已经有全文了。
    摘要现在只走 summary 字段，不再冒充正文。

    少数源没有 content:encoded，把全文塞在 description 里；长到不像摘要
    时才当正文用，否则同样会重演摘要冒充正文的问题。
    """
    contents = item.get("content")
    if isinstance(contents, list) and contents:
        best = max(contents, key=lambda c: len(c.get("value") or ""))
        value = best.get("value")
        if value:
            return str(value)

    summary = item.get("summary")
    if summary:
        raw = str(summary)
        if len(_TAG_RE.sub("", raw)) >= EXCERPT_MAX_CHARS:
            return raw
    return None


def _summary(item: dict) -> str | None:
    raw = item.get("summary")
    if not raw:
        return None
    plain = _TAG_RE.sub("", str(raw))
    plain = html.unescape(plain).strip()
    if len(plain) > _MAX_SUMMARY_CHARS:
        plain = plain[:_MAX_SUMMARY_CHARS].rstrip() + "…"
    return plain or None


def _feed_author(feed: dict) -> str:
    """源的作者字段。RSSHub 的 Telegram 源把频道真名放在 itunes:author，
    而 title 是「真名 - Telegram Channel」，用它剥掉平台后缀。"""
    detail = feed.get("author_detail")
    if isinstance(detail, dict):
        name = _text(detail.get("name"))
        if name:
            return name
    return _text(feed.get("author"))


def _feed_image(feed: dict) -> str | None:
    image = feed.get("image")
    if isinstance(image, dict):
        href = image.get("href") or image.get("url")
        if href:
            return str(href)
    return None


def _entry_image(item: dict, content_html: str | None) -> str | None:
    for media in item.get("media_content", []) or []:
        url = media.get("url")
        if url:
            return str(url)
    for thumb in item.get("media_thumbnail", []) or []:
        url = thumb.get("url")
        if url:
            return str(url)
    for link in item.get("links", []) or []:
        if link.get("rel") == "enclosure" and str(link.get("type", "")).startswith("image/"):
            href = link.get("href")
            if href:
                return str(href)
    if content_html:
        match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', content_html, re.IGNORECASE)
        if match:
            return html.unescape(match.group(1))
    return None


def _enclosure_url(item: dict, kind: str) -> str | None:
    for link in item.get("links", []) or []:
        if link.get("rel") != "enclosure":
            continue
        mime = str(link.get("type", ""))
        if mime.startswith(f"{kind}/"):
            href = link.get("href")
            if href:
                return str(href)
    return None
