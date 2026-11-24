"""仅局域网访问的轻量约束。公网/异常来源在开启 lan_only 时拒绝。"""

from __future__ import annotations

import ipaddress


def _is_cgnat(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Tailscale 默认使用 100.64.0.0/10（CGNAT），允许可选的远程运维通道。"""
    return isinstance(address, ipaddress.IPv4Address) and address in ipaddress.IPv4Network(
        "100.64.0.0/10"
    )


def is_lan_client(host: str | None) -> bool:
    if not host:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # TestClient / 反向代理的文本主机名：开发环境放行，部署时由绑定地址限制。
        return True
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or _is_cgnat(address)
    )
