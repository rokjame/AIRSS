"""源类型抽象。

三种类型的差异只在"如何把一次 HTTP 响应变成 ParsedFeed"：
- rss：交给 feedparser
- xpath：用 CSS/XPath 规则从网页里抠出条目
- script：执行外部命令，读它输出的 RSS/JSON（执行见 `airss.feed.scripts`）

抓取本身（HTTP、SSRF 校验、体积上限、超时）对所有类型都一样，
所以放在 Source 之外，避免每个适配器重复实现一遍安全检查。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from airss.feed.model import FeedFormatError, ParsedFeed, RawEntry

TYPE_RSS = "rss"
TYPE_XPATH = "xpath"
TYPE_SCRIPT = "script"
SOURCE_TYPES = (TYPE_RSS, TYPE_XPATH, TYPE_SCRIPT)


class ParseContext(Protocol):
    """解析需要的上下文。目前只有 base_url，用于把相对链接补成绝对链接。"""

    base_url: str


@dataclass(frozen=True)
class ParseRequest:
    body: bytes
    content_type: str
    url: str


class Source(Protocol):
    """源适配器。实现者只需要关心字节流到 ParsedFeed 的转换。"""

    type: str

    def parse(self, request: ParseRequest, config: dict[str, object]) -> ParsedFeed: ...


class RSSSource:
    type = TYPE_RSS

    def parse(self, request: ParseRequest, config: dict[str, object]) -> ParsedFeed:
        from airss.feed import rss

        return rss.parse(request.body)


class XPathSource:
    """用选择器规则从普通网页抓条目。

    config 形如：
        {"item": "article.post", "title": "h2 a", "link": "h2 a@href",
         "date": "time@datetime", "summary": "p"}
    选择器支持 CSS；带 `@attr` 后缀时取属性值而不是文本。
    """

    type = TYPE_XPATH

    def parse(self, request: ParseRequest, config: dict[str, object]) -> ParsedFeed:
        from airss.feed import xpath

        return xpath.parse(request.body, request.url, config)


class ScriptSource:
    """解析脚本的输出。

    执行脚本本身由 `airss.feed.scripts` 负责（它管路径、解释器、超时、
    输出上限），这里只把拿到的字节当成 JSON 数组或 RSS/Atom 解析。
    两个模块分开放的理由：这个类在事件循环里被同步调用，而执行脚本必须
    放到线程里；把子进程逻辑塞进 parse() 会把 async 传染到整个 Source 协议。
    """

    type = TYPE_SCRIPT

    def parse(self, request: ParseRequest, config: dict[str, object]) -> ParsedFeed:
        body = request.body.strip()
        if body.startswith(b"[") or body.startswith(b"{"):
            return _parse_json_entries(body)
        from airss.feed import rss

        try:
            return rss.parse(body)
        except FeedFormatError as exc:
            raise FeedFormatError(f"脚本输出既不是 JSON 也不是 RSS：{exc}") from None


def _parse_json_entries(body: bytes) -> ParsedFeed:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise FeedFormatError(f"脚本输出的 JSON 无法解析：{exc}") from None

    items = payload if isinstance(payload, list) else payload.get("items", [])
    if not isinstance(items, list):
        raise FeedFormatError("脚本输出的 JSON 必须是条目数组，或含 items 数组的对象")

    entries = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entries.append(
            RawEntry(
                title=str(item.get("title") or ""),
                url=item.get("url") or item.get("link"),
                guid=item.get("id") or item.get("guid"),
                author=item.get("author"),
                summary=item.get("summary"),
                content_html=item.get("content") or item.get("content_html"),
            )
        )
    return ParsedFeed(entries=entries)


def build_source(source_type: str) -> Source:
    """按类型取适配器。未知类型直接报错，不静默回退。"""
    if source_type == TYPE_RSS:
        return RSSSource()
    if source_type == TYPE_XPATH:
        return XPathSource()
    if source_type == TYPE_SCRIPT:
        return ScriptSource()
    raise FeedFormatError(f"未知的源类型：{source_type}")
