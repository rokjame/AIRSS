import pytest

from airss.feed.urls import URLError, domain_of, normalize_url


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
