"""OPML 解析。

现实中的 OPML 文件大多不是干净的 XML：从邮件客户端导出的、手改过的、
用文本编辑器保存成 GBK 的，都会带未转义的 `&`、裸控制字符、重复根节点。
导入是"搬家"动作，一次失败意味着用户要手工重加几十个源，所以这里宁可
降级到正则扫描，也不直接报错。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

# 未转义的 & 后面不跟实体名时才是错误。已经写成 &amp; 的不能二次转义，
# 否则文本里会真的出现 "&amp;" 字样。
_BARE_AMP = re.compile(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]{1,31}|#\d{1,7}|#x[0-9a-fA-F]{1,6});)")
# XML 1.0 不允许的控制字符（保留 \t \n \r）
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_OUTLINE_TAG = re.compile(r"<outline\b([^>]*?)/?>", re.IGNORECASE | re.DOTALL)
_ATTR = re.compile(
    r"""([a-zA-Z_:][\w.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
    re.DOTALL,
)

MAX_OUTLINES = 5000


@dataclass(frozen=True)
class OpmlEntry:
    """一个订阅。category 是 "A/B" 形式的路径，'' 表示未分类。"""

    url: str
    title: str
    category: str
    html_url: str | None = None


class OpmlError(ValueError):
    """文件完全无法解析。message 直接给用户看。"""


def _clean_attrs(raw: dict[str, str]) -> dict[str, str]:
    return {key.lower(): value.strip() for key, value in raw.items() if value is not None}


def _text_of(node: ET.Element) -> str:
    for key in ("text", "title"):
        value = (node.get(key) or "").strip()
        if value:
            return value
    return ""


def _category_of(parts: list[str]) -> str:
    return "/".join(part for part in parts if part)


def _walk(node: ET.Element, ancestors: list[str], out: list[OpmlEntry]) -> None:
    for child in node:
        if not isinstance(child.tag, str) or child.tag.lower() != "outline":
            continue
        url = (child.get("xmlUrl") or child.get("xmlurl") or "").strip()
        label = _text_of(child)
        if url:
            out.append(
                OpmlEntry(
                    url=url,
                    title=label or url,
                    category=_category_of(ancestors),
                    html_url=(child.get("htmlUrl") or child.get("htmlurl") or "").strip() or None,
                )
            )
            # 一个订阅下通常还有嵌套 outline（某些客户端这么存子分类），
            # 但把它当成目录处理会更符合预期：继续往下走，路径带上它自己
            _walk(child, [*ancestors, label] if label else ancestors, out)
        else:
            # 纯目录节点
            _walk(child, [*ancestors, label] if label else ancestors, out)


def _repair(text: str) -> str:
    text = _CONTROL_CHARS.sub("", text)
    text = text.lstrip("\ufeff")
    text = _BARE_AMP.sub("&amp;", text)
    return text


def _parse_xml(text: str) -> list[OpmlEntry] | None:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    body = root
    # 标准文件是 opml > body > outline
    for child in root:
        if isinstance(child.tag, str) and child.tag.lower() == "body":
            body = child
            break
    entries: list[OpmlEntry] = []
    _walk(body, [], entries)
    return entries


def _parse_by_regex(text: str, *, html_base: str = "") -> list[OpmlEntry]:
    """最后的兜底：逐个 `<outline>` 标签抓属性。

    拿不到层级，只能把带 xmlUrl 的节点都当成未分类。总比让用户重加好。
    """
    entries: list[OpmlEntry] = []
    for match in _OUTLINE_TAG.finditer(text):
        attrs = _clean_attrs(
            {
                (m.group(1) or ""): (m.group(2) if m.group(2) is not None else (m.group(3) or ""))
                for m in _ATTR.finditer(match.group(1))
            }
        )
        url = attrs.get("xmlurl", "")
        if not url:
            continue
        entries.append(
            OpmlEntry(
                url=url,
                title=attrs.get("text") or attrs.get("title") or url,
                category="",
                html_url=attrs.get("htmlurl") or None,
            )
        )
        if len(entries) >= MAX_OUTLINES:
            break
    return entries


def parse(data: bytes | str) -> list[OpmlEntry]:
    """解析 OPML，返回按出现顺序排列的订阅列表。

    无法解析出任何订阅时抛 OpmlError——和"文件里有 0 个订阅"不是一回事，
    前者值得提示用户换文件，后者是一个合法的空结果。
    """
    if isinstance(data, bytes):
        text = _decode(data)
    else:
        text = data

    stripped = text.strip()
    if not stripped:
        raise OpmlError("文件是空的")

    entries = _parse_xml(stripped)
    if entries is None:
        entries = _parse_xml(_repair(stripped))

    if entries is None:
        repaired = _repair(stripped)
        entries = _parse_by_regex(repaired)
        if not entries:
            raise OpmlError("无法解析这个文件，请确认是 OPML 格式")

    if len(entries) > MAX_OUTLINES:
        entries = entries[:MAX_OUTLINES]

    return _dedupe(entries)


def _decode(data: bytes) -> str:
    """按 XML 声明里的编码解，没有就 UTF-8，再退 GB18030。

    国内客户端导出的文件常是 GBK 且不带声明。
    """
    head = data[:200].decode("ascii", errors="ignore")
    match = re.search(r'encoding\s*=\s*["\']([\w.-]+)["\']', head, re.IGNORECASE)
    candidates = [match.group(1)] if match else []
    candidates.extend(["utf-8", "gb18030"])

    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _dedupe(entries: list[OpmlEntry]) -> list[OpmlEntry]:
    """同一文件里重复出现的地址只保留第一次。"""
    seen: set[str] = set()
    unique: list[OpmlEntry] = []
    for entry in entries:
        key = entry.url.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique
