"""URL 规范化。

唯一性判定用的规范形式必须稳定：同一个物理源无论被谁用什么写法提交，
都要落到同一个字符串上。但也不能过度归一——`/feed` 与 `/blog/feed` 是
两个不同的源，把路径"清理"掉会把它们错误合并。

因此这里只做这几件事：
- 协议小写，http 统一升级为 https（同主机下视为同一源）
- 主机小写，去默认端口，去末尾点（`example.com.` 是同一个域名）
- 路径去末尾斜杠（根路径保留 `/`）
- 去片段
- 去掉已知跟踪参数，其余参数按名字排序（顺序不同不应算不同 URL）
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# 只删这些已知的营销/统计参数。用白名单反向做法（保留所有未知参数）
# 是错的：某些源用 `?cat=5` 区分内容，盲目去掉会合并不同源。
TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "utm_name",
        "utm_reader",
        "utm_referrer",
        "utm_social",
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "yclid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "ref_src",
        "_hsenc",
        "_hsmi",
        "spm",
        "scm",
        "from",
        "share_source",
        "share_medium",
    }
)

DEFAULT_PORTS = {"http": 80, "https": 443}
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
# `mailto:a@b.com` 这类没有 `//` 的写法，如果直接补 https:// 会被
# urlsplit 当成 userinfo 吞掉，静默变成另一个地址。必须先识别再拒绝。
_BARE_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?![0-9])")


class URLError(ValueError):
    """URL 无法解析或不合法。"""


def normalize_url(raw: str) -> str:
    """返回用于唯一性判定的规范形式。输入非法时抛 URLError。"""
    text = (raw or "").strip()
    if not text:
        raise URLError("URL 不能为空")
    if not _SCHEME_RE.match(text):
        bare = _BARE_SCHEME_RE.match(text)
        if bare:
            scheme = bare.group(0)[:-1].lower()
            raise URLError(f"不支持的协议：{scheme}，只接受 http 与 https")
        # 用户粘贴 `example.com/feed` 是常见情况，补上 https 而不是报错
        text = "https://" + text

    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise URLError(f"不支持的协议：{scheme}，只接受 http 与 https")
    # 统一按 https 处理：同一主机同一路径的 http 与 https 视为同一源，
    # 否则用户从两个来源各加一次会得到两个重复源。
    scheme = "https"

    try:
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError as exc:
        raise URLError(f"URL 主机或端口不合法：{exc}") from None
    if not host:
        raise URLError("URL 缺少主机名")

    is_ipv6 = ":" in host
    # 已统一为 https，443 是默认端口，写不写都一样
    keep_port = port is not None and port != 443
    if is_ipv6:
        netloc = f"[{host}]" + (f":{port}" if keep_port else "")
    elif keep_port:
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
        if not path:
            path = "/"

    query = _normalize_query(parts.query)

    return urlunsplit((scheme, netloc, path, query, ""))


def _normalize_query(query: str) -> str:
    if not query:
        return ""
    kept = [
        (key, value)
        for key, value in parse_qsl(query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    if not kept:
        return ""
    # 排序让 `?a=1&b=2` 与 `?b=2&a=1` 归一化到同一串。
    # 代价是会丢失参数原始顺序，对订阅源 URL 而言没有语义影响。
    kept.sort()
    return urlencode(kept)


def domain_of(url: str) -> str | None:
    """取主机名，用于展示与"按站点隐藏"这类功能。失败返回 None。"""
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None
