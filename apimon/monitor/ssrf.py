from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

Resolver = Callable[[str, int], Awaitable[list[str]]]


class SSRFError(Exception):
    """Raised when a target URL violates the SSRF safety policy."""


@dataclass
class PinnedURL:
    original_url: str
    pinned_url: str
    host_header: str
    sni_hostname: str
    resolved_ip: str
    dns_ms: float


def parse_networks(allowlist: Iterable[str] | None) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in allowlist or []:
        entry = str(entry).strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return networks


def _normalize_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_blocked_ip(ip: str, *, allowlist: Iterable[str] | None = None) -> bool:
    try:
        address = _normalize_ip(ipaddress.ip_address(ip.strip("[]")))
    except ValueError:
        return True
    for network in parse_networks(allowlist):
        if address.version == network.version and address in network:
            return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.is_site_local:
            return True
    return bool(
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


async def _default_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError("DNS resolution failed for the target host") from exc
    addresses: list[str] = []
    for info in infos:
        ip = str(info[4][0])
        if ip not in addresses:
            addresses.append(ip)
    return addresses


def _format_host_for_url(ip: str) -> str:
    return f"[{ip}]" if ":" in ip else ip


async def validate_and_pin(
    url: str,
    *,
    allowlist: Iterable[str] | None = None,
    resolver: Resolver | None = None,
) -> PinnedURL:
    if not url or any(ord(ch) < 32 for ch in url):
        raise SSRFError("Target URL is empty or contains control characters")
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SSRFError("Only http and https URLs are allowed")
    if not parsed.hostname:
        raise SSRFError("Target URL has no hostname")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("Credentials in target URLs are not allowed")
    host = parsed.hostname
    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFError("Target URL has an invalid port") from exc
    effective_port = port or (443 if scheme == "https" else 80)

    literal_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    started = time.perf_counter()
    if literal_ip is not None:
        addresses = [str(literal_ip)]
    else:
        resolve = resolver or _default_resolver
        addresses = await resolve(host, effective_port)
        if not addresses:
            raise SSRFError("Target host did not resolve to any address")
    dns_ms = round((time.perf_counter() - started) * 1000.0, 3)

    public_allowed: list[str] = []
    allowlisted: list[str] = []
    for address in addresses:
        try:
            normalized = str(_normalize_ip(ipaddress.ip_address(address)))
        except ValueError:
            continue
        if is_blocked_ip(normalized, allowlist=allowlist):
            continue
        # Prefer public non-allowlisted results; allowlisted internal targets are a fallback.
        if is_blocked_ip(normalized):
            allowlisted.append(normalized)
        else:
            public_allowed.append(normalized)
    candidates = public_allowed or allowlisted
    if not candidates:
        raise SSRFError("Target address is blocked by the SSRF policy (private, loopback, link-local, or metadata range)")

    chosen = candidates[0]
    host_for_url = _format_host_for_url(chosen)
    netloc = host_for_url if port is None else f"{host_for_url}:{port}"
    pinned_url = urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))
    original_host = parsed.hostname
    host_header = original_host if parsed.port is None or parsed.port == (443 if scheme == "https" else 80) else f"{original_host}:{parsed.port}"
    if ":" in original_host:
        host_header = f"[{original_host}]" + (f":{parsed.port}" if parsed.port and parsed.port != (443 if scheme == "https" else 80) else "")
    return PinnedURL(
        original_url=url,
        pinned_url=pinned_url,
        host_header=host_header,
        sni_hostname=original_host,
        resolved_ip=chosen,
        dns_ms=dns_ms,
    )
