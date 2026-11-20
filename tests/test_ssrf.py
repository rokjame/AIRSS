import ipaddress

import pytest

from airss.feed.ssrf import SSRFError, check_url


def fake_resolver(mapping: dict[str, list[str]]):
    def resolve(host, port, *args, **kwargs):
        if host not in mapping:
            import socket

            raise socket.gaierror(f"unknown host {host}")
        return [
            (2, 1, 6, "", (ip, 0)) if ":" not in ip else (23, 1, 6, "", (ip, 0, 0, 0))
            for ip in mapping[host]
        ]

    return resolve


PUBLIC = fake_resolver(
    {
        "example.com": ["93.184.216.34"],
        "multi.example.com": ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"],
        "rebind.example.com": ["93.184.216.34", "127.0.0.1"],
    }
)


def test_public_address_is_allowed():
    target = check_url("https://example.com/feed", resolver=PUBLIC)
    assert target.host == "example.com"
    assert target.resolved_ips == ("93.184.216.34",)


def test_loopback_literal_is_blocked():
    with pytest.raises(SSRFError, match="内网或保留地址"):
        check_url("http://127.0.0.1:8080/feed")


def test_cloud_metadata_is_blocked():
    with pytest.raises(SSRFError, match="内网或保留地址"):
        check_url("http://169.254.169.254/latest/meta-data/")


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5/feed",
        "http://192.168.1.1/feed",
        "http://172.16.0.1/feed",
        "http://[::1]/feed",
        "http://[fc00::1]/feed",
        "http://[fe80::1]/feed",
        "http://0.0.0.0/feed",
    ],
)
def test_private_and_reserved_ranges_are_blocked(url: str):
    with pytest.raises(SSRFError):
        check_url(url)


def test_hostname_resolving_to_loopback_is_blocked():
    """DNS 指向内网同样危险，不能只看字面量。"""
    with pytest.raises(SSRFError, match="内网或保留地址"):
        check_url("https://rebind.example.com/feed", resolver=PUBLIC)


def test_hostname_with_mixed_public_and_private_is_blocked():
    """多 A 记录里只要有一条指向内网就拒绝：攻击者可能只控制其中一条。"""
    resolver = fake_resolver({"mixed.example.com": ["93.184.216.34", "10.0.0.1"]})
    with pytest.raises(SSRFError):
        check_url("https://mixed.example.com/feed", resolver=resolver)


def test_non_web_ports_are_blocked():
    for url in ["http://example.com:22/feed", "http://example.com:6379/", "http://example.com:11211/"]:
        with pytest.raises(SSRFError, match="不允许访问端口"):
            check_url(url, resolver=PUBLIC)


def test_allowed_alternative_ports():
    assert check_url("http://example.com:8080/feed", resolver=PUBLIC).port == 8080
    assert check_url("https://example.com:8443/feed", resolver=PUBLIC).port == 8443


def test_arbitrary_port_is_allowed_once_private_networks_are_allowed(monkeypatch):
    """放开内网访问后端口白名单不再有意义：自建 RSS 常跑在 :3000 / :5000 / :8000。"""
    monkeypatch.setenv("AIRSS_ALLOW_PRIVATE_NETWORKS", "1")
    assert check_url("http://127.0.0.1:3000/feed").port == 3000
    assert check_url("http://192.168.1.20:5000/feed").port == 5000
    assert check_url("https://example.com:8000/feed", resolver=PUBLIC).port == 8000


def test_non_web_ports_are_still_blocked_without_private_access(monkeypatch):
    """未放开内网时白名单必须仍然生效。"""
    monkeypatch.delenv("AIRSS_ALLOW_PRIVATE_NETWORKS", raising=False)
    with pytest.raises(SSRFError, match="不允许访问端口 3000"):
        check_url("http://example.com:3000/feed", resolver=PUBLIC)


def test_private_access_does_not_bypass_scheme_check(monkeypatch):
    """放开内网只影响端口与地址判断，协议限制照旧。"""
    monkeypatch.setenv("AIRSS_ALLOW_PRIVATE_NETWORKS", "1")
    with pytest.raises(SSRFError, match="只允许抓取"):
        check_url("ftp://127.0.0.1:3000/feed")


def test_userinfo_is_rejected():
    """`https://example.com@127.0.0.1/` 在浏览器里主机是 127.0.0.1。"""
    with pytest.raises(SSRFError, match="用户名或密码"):
        check_url("https://user:pass@example.com/feed", resolver=PUBLIC)


def test_non_http_scheme_is_rejected():
    for url in ["file:///etc/passwd", "gopher://example.com/", "ftp://example.com/feed"]:
        with pytest.raises(SSRFError, match="只允许抓取"):
            check_url(url, resolver=PUBLIC)


def test_unresolvable_host_is_reported():
    with pytest.raises(SSRFError, match="无法解析主机名"):
        check_url("https://does-not-exist.example/feed", resolver=PUBLIC)


def test_ipv4_mapped_ipv6_is_blocked():
    with pytest.raises(SSRFError):
        check_url("http://[::ffff:127.0.0.1]/feed")


def test_nat64_embedded_private_ipv4_is_blocked():
    with pytest.raises(SSRFError):
        check_url("http://[64:ff9b::7f00:1]/feed")


def test_public_ipv6_is_allowed():
    target = check_url("https://multi.example.com/feed", resolver=PUBLIC)
    assert len(target.resolved_ips) == 2


def test_fake_ip_resolved_from_domain_is_allowed():
    fake_dns = fake_resolver({
        "news.example.com": ["198.18.0.98", "2001:2::5e"],
    })
    target = check_url("https://news.example.com/feed", resolver=fake_dns)
    assert target.host == "news.example.com"
    assert target.resolved_ips == ("198.18.0.98", "2001:2::5e")


def test_fake_ip_literal_is_blocked():
    with pytest.raises(SSRFError, match="内网或保留地址"):
        check_url("http://198.18.0.1/feed")
    with pytest.raises(SSRFError, match="内网或保留地址"):
        check_url("http://[2001:2::1]/feed")


@pytest.mark.parametrize(
    "raw",
    [
        "93.184.216.34",
        "127.0.0.1",
        "10.1.2.3",
        "169.254.169.254",
        "224.0.0.1",
        "::1",
        "fc00::1",
    ],
)
def test_is_blocked_matches_expected(raw: str):
    from airss.feed.ssrf import _is_blocked

    address = ipaddress.ip_address(raw)
    expected = raw != "93.184.216.34"
    assert _is_blocked(address) is expected
