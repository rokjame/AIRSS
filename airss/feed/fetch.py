"""HTTP 抓取。

三条硬性限制，都是为了让"加一个源"不能变成攻击手段：
- 体积上限：不限制的话一个 4GB 的响应能把内存吃掉
- 总超时：慢速攻击（每秒发一个字节）能永久占住连接
- 重定向逐跳校验：`https://evil.com` 302 到 `http://127.0.0.1` 是最常见的
  绕过 SSRF 校验的方法，httpx 自带的 follow_redirects 不会重新校验
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

from airss.feed.ssrf import SSRFError, check_url

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"

DEFAULT_MAX_BYTES = 8 * 1024 * 1024  # 8MB
DEFAULT_MAX_REDIRECTS = 5
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 30.0
TOTAL_TIMEOUT = 60.0


class FetchError(RuntimeError):
    """抓取失败。消息面向用户，不含内部细节。"""


@dataclass(frozen=True)
class FetchResult:
    body: bytes
    content_type: str
    final_url: str
    status: int
    # 服务端支持条件请求时，下次可以用它换 304
    etag: str | None = None
    last_modified: str | None = None


async def fetch(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    etag: str | None = None,
    last_modified: str | None = None,
    resolver: object = None,
    extra_headers: dict[str, str] | None = None,
) -> FetchResult:
    """抓取 URL。失败时抛 FetchError，SSRF 拒绝抛 SSRFError。

    重定向手工跟随，因为每一跳都要重新做 SSRF 校验。

    `extra_headers` 只用于补一两个业务头（例如抓图时的 Referer），
    每一跳都会带上；本函数不提供任意改写请求体的能力。
    """
    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
            follow_redirects=False,  # 必须关掉，由本函数逐跳校验
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
        )

    try:
        return await _fetch_with_redirects(
            client,
            url,
            max_bytes=max_bytes,
            max_redirects=max_redirects,
            etag=etag,
            last_modified=last_modified,
            resolver=resolver,
            extra_headers=extra_headers,
        )
    finally:
        if own_client:
            await client.aclose()


async def _fetch_with_redirects(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int,
    max_redirects: int,
    etag: str | None,
    last_modified: str | None,
    resolver: object,
    extra_headers: dict[str, str] | None = None,
) -> FetchResult:
    current = url
    deadline = time.monotonic() + TOTAL_TIMEOUT

    for hop in range(max_redirects + 1):
        target = check_url(current, resolver=resolver)

        headers: dict[str, str] = dict(extra_headers or {})
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("抓取超过总时长上限，已中止")

        try:
            async with client.stream(
                "GET",
                current,
                headers=headers,
                timeout=httpx.Timeout(min(READ_TIMEOUT, remaining), connect=CONNECT_TIMEOUT),
            ) as response:
                # 304 也落在 3xx 里，必须先判断，否则会被当成"没有 Location 的重定向"
                if response.status_code == 304:
                    return FetchResult(
                        body=b"",
                        content_type="",
                        final_url=current,
                        status=304,
                        etag=etag,
                        last_modified=last_modified,
                    )

                if response.has_redirect_location:
                    location = response.headers["location"]
                    current = str(httpx.URL(current).join(location))
                    log.debug("第 %d 跳重定向：%s → %s", hop + 1, url, current)
                    continue

                if response.status_code >= 400:
                    raise FetchError(_status_message(response.status_code))

                body = await _read_capped(response, max_bytes)
                return FetchResult(
                    body=body,
                    content_type=response.headers.get("content-type", ""),
                    final_url=current,
                    status=response.status_code,
                    etag=response.headers.get("etag"),
                    last_modified=response.headers.get("last-modified"),
                )
        except httpx.TimeoutException:
            raise FetchError("抓取超时，站点响应过慢") from None
        except httpx.HTTPError as exc:
            raise FetchError(f"网络请求失败：{_network_message(exc)}") from None

    raise FetchError(f"重定向次数超过 {max_redirects} 次，已中止")


async def _read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    """边读边计数，超限立刻断开。

    不能先读完再判断长度：Content-Length 可以是假的，或者根本没有。
    """
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise FetchError(
            f"响应体 {int(declared) // 1024} KB 超过上限 {max_bytes // 1024} KB"
        )

    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise FetchError(f"响应体超过上限 {max_bytes // 1024} KB，已中止读取")
        chunks.append(chunk)
    return b"".join(chunks)


def _status_message(code: int) -> str:
    if code == 401 or code == 403:
        return f"站点拒绝访问（HTTP {code}），可能需要认证或屏蔽了抓取"
    if code == 404:
        return "源地址不存在（HTTP 404），请检查链接是否变更"
    if code == 429:
        return "站点限流（HTTP 429），请降低刷新频率"
    if code >= 500:
        return f"站点服务器错误（HTTP {code}），稍后重试"
    return f"抓取失败（HTTP {code}）"


def _network_message(exc: httpx.HTTPError) -> str:
    """把 httpx 的异常翻译成用户能看懂的话。"""
    if isinstance(exc, httpx.ConnectError):
        return "无法建立连接，域名可能无法解析或站点不可达"
    if isinstance(exc, httpx.TooManyRedirects):
        return "重定向次数过多"
    if isinstance(exc, httpx.UnsupportedProtocol):
        return "不支持的协议"
    return str(exc) or exc.__class__.__name__


__all__ = [
    "DEFAULT_MAX_BYTES",
    "FetchError",
    "FetchResult",
    "SSRFError",
    "fetch",
]
