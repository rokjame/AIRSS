"""SSRF 防护。

抓取目标 URL 完全由用户输入决定，这是本项目最直接的攻击面：
不加限制的话，`http://127.0.0.1:8080/api/admin/users` 或
`http://169.254.169.254/latest/meta-data/` 会被服务端主动请求，
把内网接口和云凭据暴露给任何能加源的人。

难点在于 DNS 解析与真正连接之间存在时间差（DNS rebinding）：
校验时域名解析到公网 IP，实际连接时却解析到内网 IP。彻底解法是
把校验过的 IP 直接用于连接，跳过二次解析；这里是第一道防线，
额外再拒绝非标准端口与重定向到内网地址。
"""

from __future__ import annotations

import ipaddress
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

# 默认只放行这几个端口：Web 服务不该通过 22、6379、11211 这类端口访问，
# 而这些端口正是内网探测最常打的目标。
# 它针对的是「探测内网某台机器的服务」，因此只在禁止访问内网时才有意义；
# 一旦设置了 AIRSS_ALLOW_PRIVATE_NETWORKS，白名单就自动失效（见 check_url）。
ALLOWED_PORTS = frozenset({80, 443, 8080, 8443})

# Clash / Mihomo / Sing-box 等代理客户端 Fake-IP / TUN 模式虚拟网段
# 198.18.0.0/15 (RFC 2544 基准测试) 与 2001:2::/48 (RFC 5188 基准测试)
# 当用户使用透明代理 / TUN 模式时，海外域名在本地会被合成解析到此范围。
# 由于流量完全被代理捕获转发到真实外部服务器，且该网段绝无内网敏感服务，放行域名解析的 Fake-IP 是安全的。
_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)


def _is_fake_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(
        address in net for net in _FAKE_IP_NETWORKS if net.version == address.version
    )


BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "0.0.0.0/8",          # 本网络
        "10.0.0.0/8",         # 私有
        "100.64.0.0/10",      # 运营商级 NAT
        "127.0.0.0/8",        # 回环
        "169.254.0.0/16",     # 链路本地，含云元数据 169.254.169.254
        "172.16.0.0/12",      # 私有
        "192.0.0.0/24",       # IETF 协议分配
        "192.0.2.0/24",       # 文档
        "192.168.0.0/16",     # 私有
        "198.18.0.0/15",      # 基准测试
        "198.51.100.0/24",    # 文档
        "203.0.113.0/24",     # 文档
        "224.0.0.0/4",        # 组播
        "240.0.0.0/4",        # 保留
        "::1/128",            # IPv6 回环
        "fc00::/7",           # IPv6 唯一本地
        "fe80::/10",          # IPv6 链路本地
        "ff00::/8",           # IPv6 组播
    )
)

# NAT64 与 6to4 会把 IPv6 地址映射到 IPv4，必须按内嵌的 IPv4 判断
_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")
_SIX_TO_FOUR_PREFIX = ipaddress.ip_network("2002::/16")


class SSRFError(ValueError):
    """目标地址不允许访问。消息可直接展示给用户。"""


@dataclass(frozen=True)
class Target:
    """校验通过的抓取目标。"""

    url: str
    host: str
    port: int
    resolved_ips: tuple[str, ...]


def _flag(name: str, default: str = "0") -> bool:
    """读布尔型环境变量。"""
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


# 设置页里的开关。模块级缓存：check_url 是同步函数，被抓取热路径频繁调用，
# 不能每次都去查库；由启动流程与设置写入处调 load_policy / set_allow_private 更新。
_runtime_allow_private: bool | None = None


def set_allow_private(value: bool | None) -> None:
    """写入运行时开关。`None` 表示回到「只看环境变量」。"""
    global _runtime_allow_private
    _runtime_allow_private = value


async def load_policy(db: object) -> bool:
    """从 settings 表读出开关，返回最终生效值。

    环境变量是硬开关：设了 `AIRSS_ALLOW_PRIVATE_NETWORKS=1` 就用它，
    不受设置页影响——运维明确写在 compose 里的意图不该被界面覆盖。
    """
    from airss.store import settings_schema

    try:
        stored = bool(
            await settings_schema.read_one(db, settings_schema.ALLOW_PRIVATE_NETWORKS.key)  # type: ignore[arg-type]
        )
    except Exception:  # noqa: BLE001 - 读不到就按关闭处理，不能因此让抓取全挂
        stored = False
    set_allow_private(stored)
    return _allow_private()


def _allow_private() -> bool:
    if _flag("AIRSS_ALLOW_PRIVATE_NETWORKS"):
        return True
    return _runtime_allow_private is True


def check_url(url: str, *, resolver: object = None) -> Target:
    """校验 URL 是否允许抓取。不允许时抛 SSRFError。"""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise SSRFError(f"只允许抓取 http/https 地址，收到的是 {parts.scheme or '空协议'}")

    host = (parts.hostname or "").strip()
    if not host:
        raise SSRFError("URL 缺少主机名")

    # 用户信息段可以伪装真实主机：`https://example.com@127.0.0.1/`
    # 浏览器眼里主机是 127.0.0.1，这里提前拒绝省得混淆。
    if parts.username or parts.password:
        raise SSRFError("URL 不允许包含用户名或密码")

    allow_private = _allow_private()

    port = parts.port or (443 if parts.scheme == "https" else 80)
    # 端口白名单防的是「扫内网某台机器的 22/6379/11211」。既然已经允许
    # 访问内网，再卡端口就只是挡住自建服务（:1200、:3000、:8000 之类），
    # 所以这种情况下让它失效；否则自建 RSS 服务永远订阅不上。
    if not allow_private and port not in ALLOWED_PORTS:
        raise SSRFError(
            f"不允许访问端口 {port}，默认只放行 80、443、8080、8443。"
            "如果这是自建服务（RSSHub、Miniflux 之类），"
            "请让管理员在「设置 → 高级设置 → 允许订阅内网与自建源」里打开开关。"
        )

    is_literal_ip = False
    try:
        ipaddress.ip_address(host)
        is_literal_ip = True
    except ValueError:
        pass

    ips = _resolve(host, resolver)
    allow_fake_ip = os.environ.get("AIRSS_ALLOW_FAKE_IP", "1").strip().lower() not in {"0", "false", "no", "off"}

    for ip_text in ips:
        address = ipaddress.ip_address(ip_text)
        if allow_private:
            continue
        if allow_fake_ip and not is_literal_ip and _is_fake_ip(address):
            continue
        if _is_blocked(address):
            raise SSRFError(
                f"目标地址 {host} 指向内网或保留地址，已被拒绝。"
                "如果这是你自建的源，请在「设置 → 高级设置 → 允许订阅内网与自建源」里打开开关。"
            )

    return Target(url=url, host=host, port=port, resolved_ips=tuple(ips))


def _resolve(host: str, resolver: object) -> list[str]:
    """解析主机名。字面量 IP 直接返回，不做 DNS 查询。"""
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [str(literal)]

    getaddrinfo = resolver or socket.getaddrinfo
    try:
        infos = getaddrinfo(host, None)  # type: ignore[operator]
    except socket.gaierror as exc:
        raise SSRFError(f"无法解析主机名 {host}：{exc}") from None

    ips = {str(info[4][0]) for info in infos}
    if not ips:
        raise SSRFError(f"主机名 {host} 没有解析到任何地址")
    return sorted(ips)


def _is_blocked(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(address)
        if embedded is not None:
            return _is_blocked(embedded)
        if address.ipv4_mapped is not None:
            return _is_blocked(address.ipv4_mapped)

    if address.is_private or address.is_loopback or address.is_link_local:
        return True
    if address.is_multicast or address.is_reserved or address.is_unspecified:
        return True
    return any(address in network for network in BLOCKED_NETWORKS if network.version == address.version)


def _embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """取出 NAT64 / 6to4 里内嵌的 IPv4，用于判断。"""
    if address in _NAT64_PREFIX:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    if address in _SIX_TO_FOUR_PREFIX:
        # 2002:xxxx:xxxx::/48 的前 32 位是 IPv4
        return ipaddress.IPv4Address((int(address) >> 80) & 0xFFFFFFFF)
    return None
