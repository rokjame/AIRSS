"""OPML 导出。

分类是 "A/B" 的路径，导出时必须还原成嵌套 outline，否则别的阅读器
会把整串 "A/B" 当成一个平铺的分类名。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from airss.store.db import Database

TITLE = "AIRSS 订阅"


@dataclass(frozen=True)
class ExportEntry:
    url: str
    title: str
    category: str = ""
    html_url: str | None = None


def _split(category: str) -> list[str]:
    return [part for part in (category or "").split("/") if part]


def generate(entries: list[ExportEntry], *, title: str = TITLE) -> bytes:
    """生成 OPML 2.0 字节串，可直接作为下载响应体。"""
    root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = title
    body = ET.SubElement(root, "body")

    # 先按分类分组，保持用户给的顺序
    groups: dict[str, list[ExportEntry]] = {}
    for entry in entries:
        groups.setdefault((entry.category or "").strip(), []).append(entry)

    for category, items in groups.items():
        container = body
        path = _split(category)
        for label in path:
            existing = None
            for child in container:
                if child.get("text") == label and not child.get("xmlUrl"):
                    existing = child
                    break
            container = existing if existing is not None else ET.SubElement(
                container, "outline", {"text": label, "title": label}
            )
        for item in items:
            attrs = {
                "type": "rss",
                "text": item.title or item.url,
                "title": item.title or item.url,
                "xmlUrl": item.url,
            }
            if item.html_url:
                attrs["htmlUrl"] = item.html_url
            ET.SubElement(container, "outline", attrs)

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def filename(title: str = TITLE) -> str:
    """下载文件名。OPML 文件名带中文在部分客户端会乱码，这里保持 ASCII。"""
    _ = title
    return "airss-subscriptions.opml"


async def export_for_user(db: Database, user_id: int) -> bytes:
    """按当前用户的订阅生成 OPML。

    只读 subscriptions：未订阅的公共源不该出现在我的导出文件里，
    否则换到别的阅读器后会多出一堆没订过的源。
    """
    rows = await db.fetch_all(
        """
        SELECT f.url AS url, COALESCE(s.custom_title, f.title) AS title,
               s.category AS category, f.link AS html_url
        FROM subscriptions s
        JOIN feeds f ON f.id = s.feed_id
        WHERE s.user_id = ?
        ORDER BY s.category, s.position, s.feed_id
        """,
        (user_id,),
    )
    return generate(
        [
            ExportEntry(
                url=str(row["url"]),
                title=str(row["title"] or row["url"]),
                category=str(row["category"] or ""),
                html_url=row["html_url"],
            )
            for row in rows
        ]
    )


__all__ = ["ExportEntry", "TITLE", "export_for_user", "filename", "generate"]
