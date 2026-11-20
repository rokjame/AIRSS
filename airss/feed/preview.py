"""添加源之前的预览校验：抓一次、解析、返回标题与样例条目，不落库。

用户粘贴一个链接时最需要知道的是"这个地址到底是源还是一张普通网页"。
预览必须真的解析，而不是只看 content-type——很多 RSS 服务返回 text/html。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import httpx

from airss.feed import scripts
from airss.feed.fetch import fetch
from airss.feed.model import FeedFormatError, ParsedFeed
from airss.feed.source import TYPE_RSS, TYPE_SCRIPT, ParseRequest, build_source
from airss.feed.urls import URLError, fetchable_url, normalize_url

log = logging.getLogger(__name__)

# 预览只展示这么多条，够用户确认是不是想要的源
PREVIEW_ENTRIES = 5


class PreviewError(ValueError):
    """预览失败。message 直接给用户看，不要带堆栈味道。"""


@dataclass(frozen=True)
class PreviewEntry:
    title: str
    url: str | None
    published_at: str | None


@dataclass(frozen=True)
class PreviewResult:
    url: str
    url_normalized: str
    title: str
    link: str | None
    description: str | None
    image_url: str | None
    entry_count: int
    entries: list[PreviewEntry]


async def preview(
    url: str,
    *,
    source_type: str = TYPE_RSS,
    source_config: dict[str, object] | None = None,
    client: httpx.AsyncClient | None = None,
    resolver: object = None,
    data_dir: Path | None = None,
) -> PreviewResult:
    """抓取并解析，失败抛 PreviewError（消息可直接展示给用户）。

    `url` 对脚本源没有实际用途（脚本自己决定抓什么），但仍要填一个用于唯一性
    判定的地址，所以照常规范化一遍。脚本源必须有 `data_dir` 才能定位脚本。
    """
    raw = (url or "").strip()
    if not raw:
        raise PreviewError("请填写订阅地址")

    try:
        normalized = normalize_url(raw)
        # 抓取要用保留原协议的地址：normalize_url 会把 http 改写成 https，
        # 而自建的 RSSHub / Miniflux 通常只监听 http。
        target = fetchable_url(raw)
    except URLError as exc:
        raise PreviewError(f"地址格式不正确：{exc}") from None

    if source_type == TYPE_SCRIPT:
        parsed = await _parse_script(target, source_config or {}, data_dir)
    else:
        try:
            result = await fetch(target, client=client, resolver=resolver)
        except Exception as exc:  # noqa: BLE001 - 全部转成可读消息
            raise PreviewError(str(exc) or "无法访问该地址") from None

        if result.status == 304:
            raise PreviewError("该地址返回 304，无法预览")

        try:
            parsed = build_source(source_type).parse(
                ParseRequest(
                    body=result.body, content_type=result.content_type, url=result.final_url
                ),
                source_config or {},
            )
        except FeedFormatError as exc:
            raise PreviewError(f"这个地址不像订阅源：{exc}") from None

    if not parsed.entries:
        raise PreviewError("解析成功但没有找到任何文章，可能不是订阅源")

    return PreviewResult(
        url=raw,
        url_normalized=normalized,
        title=parsed.title or normalized,
        link=parsed.link,
        description=parsed.description,
        image_url=parsed.image_url,
        entry_count=len(parsed.entries),
        entries=[
            PreviewEntry(
                title=entry.title,
                url=entry.url,
                published_at=entry.published_at.isoformat() if entry.published_at else None,
            )
            for entry in parsed.entries[:PREVIEW_ENTRIES]
        ],
    )


async def _parse_script(
    url: str, config: dict[str, object], data_dir: Path | None
) -> ParsedFeed:
    if data_dir is None:
        raise PreviewError("脚本源需要数据目录才能定位脚本")

    try:
        body = await scripts.run(data_dir, config)
    except scripts.ScriptError as exc:
        raise PreviewError(str(exc)) from None

    try:
        return build_source(TYPE_SCRIPT).parse(
            ParseRequest(body=body, content_type="", url=url), config
        )
    except FeedFormatError as exc:
        raise PreviewError(f"脚本输出无法解析：{exc}") from None
