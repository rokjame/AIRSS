import pytest

from airss.feed.urls import URLError, domain_of, fetchable_url, normalize_url


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://Example.com/feed/", "https://example.com/feed"),
        ("http://example.com/feed", "https://example.com/feed"),
        ("example.com/feed", "https://example.com/feed"),
        ("https://example.com/feed#section-2", "https://example.com/feed"),
        ("https://example.com/feed?utm_source=twitter", "https://example.com/feed"),
        ("https://example.com/feed?fbclid=abc", "https://example.com/feed"),
        ("https://example.com/feed?UTM_Source=x", "https://example.com/feed"),
        ("https://example.com:443/feed", "https://example.com/feed"),
        ("https://example.com./feed", "https://example.com/feed"),
        ("https://example.com", "https://example.com/"),
        ("  https://example.com/feed  ", "https://example.com/feed"),
        ("https://example.com/feed//", "https://example.com/feed"),
    ],
)
def test_normalization(raw: str, expected: str):
    assert normalize_url(raw) == expected


@pytest.mark.parametrize(
    "a,b",
    [
        ("https://Example.com/feed/", "http://example.com/feed?utm_source=x"),
        ("https://example.com/feed?a=1&b=2", "https://example.com/feed?b=2&a=1"),
        ("https://example.com/feed", "https://example.com/feed?utm_medium=rss"),
    ],
)
def test_equivalent_forms_collapse(a: str, b: str):
    assert normalize_url(a) == normalize_url(b)


@pytest.mark.parametrize(
    "a,b",
    [
        # 路径不同就是不同源，不能被"清理"掉
        ("https://example.com/feed", "https://example.com/blog/feed"),
        # 不同主机不能合并
        ("https://example.com/feed", "https://example.org/feed"),
        # 非跟踪参数有语义，必须保留
        ("https://example.com/feed?cat=1", "https://example.com/feed?cat=2"),
        # 端口不同是不同服务
        ("https://example.com/feed", "https://example.com:8443/feed"),
        ("https://example.com/feed?a=1", "https://example.com/feed"),
    ],
)
def test_distinct_forms_stay_distinct(a: str, b: str):
    assert normalize_url(a) != normalize_url(b)


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "ftp://example.com/feed", "mailto:a@b.com", "https://", "javascript:alert(1)"],
)
def test_invalid_urls_raise(raw: str):
    with pytest.raises(URLError):
        normalize_url(raw)


def test_bad_port_raises_urlerror():
    with pytest.raises(URLError, match="端口"):
        normalize_url("https://example.com:99999/feed")


def test_ipv6_keeps_brackets_and_nondefault_port():
    assert normalize_url("http://[::1]:8080/feed") == "https://[::1]:8080/feed"


def test_blank_query_value_is_preserved():
    """`?cat=` 与没有参数不同，源可能靠它区分内容。"""
    assert normalize_url("https://example.com/feed?cat=") == "https://example.com/feed?cat="


def test_domain_of():
    assert domain_of("https://Example.com/feed") == "example.com"
    assert domain_of("not a url") is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        # 关键：http 不能被改写成 https。自建 RSSHub 只监听 http，
        # 改写后抓取必然「无法建立连接」。
        ("http://192.168.1.60:1200/t.me/tnews365", "http://192.168.1.60:1200/t.me/tnews365"),
        ("http://example.com/feed", "http://example.com/feed"),
        ("https://example.com/feed", "https://example.com/feed"),
        # 没有写协议时按 https 补全，与 normalize_url 的行为一致
        ("example.com/feed", "https://example.com/feed"),
        # 默认端口按各自协议去掉：http 的 80、https 的 443
        ("http://example.com:80/feed", "http://example.com/feed"),
        ("https://example.com:443/feed", "https://example.com/feed"),
        # 非默认端口必须保留
        ("http://example.com:8080/feed", "http://example.com:8080/feed"),
        ("http://[::1]:1200/feed", "http://[::1]:1200/feed"),
        # 其余整理与 normalize_url 保持一致
        ("http://Example.com/feed/", "http://example.com/feed"),
        ("http://example.com/feed?utm_source=x", "http://example.com/feed"),
        ("http://example.com/feed#frag", "http://example.com/feed"),
    ],
)
def test_fetchable_url_keeps_scheme(raw: str, expected: str):
    assert fetchable_url(raw) == expected


def test_fetchable_url_only_differs_from_normalize_in_scheme():
    """除了协议，两个函数的整理结果必须完全相同，否则同一源在库里会有两种写法。"""
    for raw in [
        "http://Example.com:1200/Feed/?utm_source=x#f",
        "https://example.com./feed//",
        "example.com/feed",
    ]:
        fetching = fetchable_url(raw)
        normalized = normalize_url(raw)
        assert fetching.split("://", 1)[1] == normalized.split("://", 1)[1]


def test_fetchable_url_rejects_invalid():
    for raw in ["", "ftp://example.com/feed", "mailto:a@b.com", "https://"]:
        with pytest.raises(URLError):
            fetchable_url(raw)
