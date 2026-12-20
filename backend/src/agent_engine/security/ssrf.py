"""Strict SSRF prevention with DNS resolution, IP normalization, and redirect pinning."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

from agent_engine.core.errors import PolicyViolationError

_CLOUD_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.azure.com",
        "100.100.100.200",
    }
)


@dataclass(frozen=True)
class ValidatedDestination:
    url: str
    scheme: str
    hostname: str
    port: int
    pinned_ips: tuple[str, ...]


def is_blocked_ip(ip_str: str) -> bool:
    """Return True for private, loopback, link-local, multicast, reserved, or unspecified IPs."""
    ip = ipaddress.ip_address(ip_str)
    # Normalize IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1).
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_outbound_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    allowed_schemes: frozenset[str] = frozenset({"https"}),
    allowed_ports: frozenset[int] = frozenset({443}),
    resolver: object | None = None,
) -> ValidatedDestination:
    """Validate URL against allowlists and DNS-resolve to block SSRF & metadata endpoints.

    Returns pinned resolved IPs so callers prevent DNS-rebinding TOCTOU divergence.
    """
    if not url or len(url) > 2048:
        raise PolicyViolationError("Outbound URL is empty or exceeds maximum length.")

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in allowed_schemes:
        raise PolicyViolationError(f"Outbound URL scheme '{scheme}' is prohibited.")

    if parsed.username or parsed.password:
        raise PolicyViolationError("Embedded credentials in outbound URLs are prohibited.")

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise PolicyViolationError("Outbound URL must include a valid hostname.")

    if hostname in _CLOUD_METADATA_HOSTS:
        raise PolicyViolationError(f"Access to cloud metadata host '{hostname}' is blocked.")

    if hostname not in {h.lower().rstrip(".") for h in allowed_hosts}:
        raise PolicyViolationError(f"Outbound host '{hostname}' is not allowlisted.")

    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    if port not in allowed_ports:
        raise PolicyViolationError(f"Outbound port {port} is not allowlisted.")

    # Resolve DNS and verify EVERY returned IP (both IPv4 & IPv6).
    getaddr = (
        getattr(resolver, "getaddrinfo", socket.getaddrinfo) if resolver else socket.getaddrinfo
    )
    try:
        infos = getaddr(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PolicyViolationError(f"Failed to resolve outbound host '{hostname}'.") from exc

    pinned_ips: list[str] = []
    for info in infos:
        addr = str(info[4][0])
        if addr in _CLOUD_METADATA_HOSTS or is_blocked_ip(addr):
            raise PolicyViolationError(
                f"Outbound host '{hostname}' resolved to disallowed IP address."
            )
        if addr not in pinned_ips:
            pinned_ips.append(addr)

    if not pinned_ips:
        raise PolicyViolationError(f"Outbound host '{hostname}' resolved to no addresses.")

    return ValidatedDestination(
        url=url,
        scheme=scheme,
        hostname=hostname,
        port=port,
        pinned_ips=tuple(pinned_ips),
    )


def validate_redirect_target(
    redirect_url: str,
    *,
    allowed_hosts: frozenset[str],
    allowed_schemes: frozenset[str] = frozenset({"https"}),
    allowed_ports: frozenset[int] = frozenset({443}),
    resolver: object | None = None,
) -> ValidatedDestination:
    """Re-validate redirect locations identically to prevent SSRF redirect bypasses."""
    return validate_outbound_url(
        redirect_url,
        allowed_hosts=allowed_hosts,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
        resolver=resolver,
    )
