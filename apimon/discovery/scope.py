from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from apimon.core.config import Settings
from apimon.core.errors import AppError
from apimon.core.time import isoformat, utcnow
from apimon.db.models import Project
from apimon.db.repositories import SettingRepository

SCOPE_SETTING_PREFIX = "discovery_scope:"
SCHEDULE_SETTING_PREFIX = "discovery_schedule:"
DEFAULT_INTERVAL_HOURS = 24
MAX_INTERVAL_HOURS = 168


def normalize_start_url(url: str) -> tuple[str, str]:
    """Return (clean start URL, origin) or raise DiscoveryError (AppError)."""
    raw = (url or "").strip()
    if not raw:
        raise AppError("invalid_url", "Enter a website URL to scan", status_code=422)
    if "://" not in raw:
        scheme = "http" if raw.startswith(("localhost", "127.0.0.1", "[::1]")) else "https"
        raw = f"{scheme}://{raw}"
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise AppError("invalid_url", "Website URL must start with http:// or https://", status_code=422)
    if not parsed.hostname:
        raise AppError("invalid_url", "Website URL is missing a hostname", status_code=422)
    if parsed.username is not None or parsed.password is not None:
        raise AppError("invalid_url", "Website URL must not contain credentials; use the auth fields instead", status_code=422)
    try:
        port = parsed.port
    except ValueError as exc:
        raise AppError("invalid_url", "Website URL has an invalid port", status_code=422) from exc
    host = parsed.hostname.lower()
    scheme = parsed.scheme.lower()
    netloc = host if ":" not in host else f"[{host}]"
    if port is not None and port not in (80, 443):
        netloc = f"{netloc}:{port}"
    origin = urlunsplit((scheme, netloc, "", "", ""))
    path = parsed.path or "/"
    clean = urlunsplit((scheme, netloc, path, parsed.query, ""))
    return clean, origin


def url_host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def url_origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if not parsed.scheme or not parsed.hostname:
            return ""
        host = parsed.hostname.lower()
        netloc = f"[{host}]" if ":" in host else host
        if parsed.port and parsed.port not in (80, 443):
            netloc += f":{parsed.port}"
        return urlunsplit((parsed.scheme.lower(), netloc, "", "", ""))
    except ValueError:
        return ""


@dataclass
class DiscoveryScope:
    hosts: list[str] = field(default_factory=list)
    allow_subdomains: bool = False
    verified: bool = False
    verification_token: str = ""
    verified_at: str | None = None
    verification_method: str | None = None
    schedule_enabled: bool = False
    schedule_interval_hours: int = DEFAULT_INTERVAL_HOURS

    @property
    def primary_host(self) -> str:
        return self.hosts[0] if self.hosts else ""

    def contains_host(self, host: str) -> bool:
        host = (host or "").lower()
        if not host:
            return False
        for allowed in self.hosts:
            allowed = allowed.lower()
            if host == allowed:
                return True
            root = allowed[4:] if allowed.startswith("www.") else allowed
            if host == root:
                return True
            if self.allow_subdomains and (host.endswith("." + root) or host.endswith("." + allowed)):
                return True
        return False

    def contains_url(self, url: str) -> bool:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return False
        return self.contains_host(parsed.hostname.lower())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def public_dict(self) -> dict[str, Any]:
        return {
            "hosts": self.hosts,
            "allow_subdomains": self.allow_subdomains,
            "verified": self.verified,
            "verified_at": self.verified_at,
            "verification_method": self.verification_method,
            "primary_host": self.primary_host,
            "schedule": {"enabled": self.schedule_enabled, "interval_hours": self.schedule_interval_hours},
        }


def default_scope_for_url(url: str) -> DiscoveryScope:
    host = url_host(url)
    hosts = [host]
    if host.startswith("www."):
        bare = host[4:]
        if bare:
            hosts.append(bare)
    return DiscoveryScope(hosts=[h for h in hosts if h], verification_token=f"apimon-verify-{secrets.token_hex(12)}")


def _scope_key(project_id: UUID) -> str:
    return f"{SCOPE_SETTING_PREFIX}{project_id}"


def _schedule_key(project_id: UUID) -> str:
    return f"{SCHEDULE_SETTING_PREFIX}{project_id}"


async def get_scope(session: AsyncSession, project: Project, settings: Settings) -> DiscoveryScope:
    repo = SettingRepository(session)
    stored = await repo.get(_scope_key(project.id), None)
    if not isinstance(stored, dict) or not stored.get("hosts"):
        if not project.base_url:
            return DiscoveryScope()
        scope = default_scope_for_url(project.base_url)
        if settings.test_mode:
            scope.verified = True
            scope.verification_method = "test_mode"
            scope.verified_at = isoformat(utcnow())
        await repo.set(_scope_key(project.id), scope.to_dict())
        await session.flush()
        return scope
    scope = DiscoveryScope(
        hosts=[str(host).lower() for host in stored.get("hosts", []) if str(host).strip()],
        allow_subdomains=bool(stored.get("allow_subdomains", False)),
        verified=bool(stored.get("verified", False)),
        verification_token=str(stored.get("verification_token") or f"apimon-verify-{secrets.token_hex(12)}"),
        verified_at=stored.get("verified_at"),
        verification_method=stored.get("verification_method"),
    )
    schedule = await repo.get(_schedule_key(project.id), {})
    if isinstance(schedule, dict):
        scope.schedule_enabled = bool(schedule.get("enabled", False))
        try:
            scope.schedule_interval_hours = max(1, min(MAX_INTERVAL_HOURS, int(schedule.get("interval_hours", DEFAULT_INTERVAL_HOURS))))
        except (TypeError, ValueError):
            scope.schedule_interval_hours = DEFAULT_INTERVAL_HOURS
    if not scope.verification_token:
        scope.verification_token = f"apimon-verify-{secrets.token_hex(12)}"
    if settings.test_mode and not scope.verified:
        scope.verified = True
        scope.verification_method = "test_mode"
        scope.verified_at = isoformat(utcnow())
    return scope


async def save_scope(session: AsyncSession, project_id: UUID, scope: DiscoveryScope) -> DiscoveryScope:
    await SettingRepository(session).set(_scope_key(project_id), scope.to_dict())
    await SettingRepository(session).set(
        _schedule_key(project_id),
        {"enabled": scope.schedule_enabled, "interval_hours": scope.schedule_interval_hours},
    )
    await session.flush()
    return scope


def ensure_verification_token(scope: DiscoveryScope) -> DiscoveryScope:
    if not scope.verification_token:
        scope.verification_token = f"apimon-verify-{secrets.token_hex(12)}"
    return scope


def verification_instructions(host: str, token: str) -> dict[str, Any]:
    return {
        "dns_txt": {"name": f"_apimon.{host}", "value": token},
        "html_meta": {"tag": f'<meta name="apimon-verification" content="{token}">', "where": "homepage <head>"},
        "file": {"path": "/.well-known/apimon-verification.txt", "content": token},
    }


def html_contains_verification_token(html: str, token: str) -> bool:
    if not token or token not in html:
        return False
    pattern = re.compile(
        r"<meta\b[^>]*\bname\s*=\s*[\"']apimon-verification[\"'][^>]*>",
        flags=re.IGNORECASE,
    )
    alternate = re.compile(
        r"<meta\b[^>]*\bcontent\s*=\s*[\"']" + re.escape(token) + r"[\"'][^>]*>",
        flags=re.IGNORECASE,
    )
    for match in pattern.finditer(html):
        if re.search(r"\bcontent\s*=\s*[\"']" + re.escape(token) + r"[\"']", match.group(0), flags=re.IGNORECASE):
            return True
    if alternate.search(html):
        for match in re.finditer(r"<meta\b[^>]*>", html, flags=re.IGNORECASE):
            tag = match.group(0)
            if token in tag and "apimon-verification" in tag.lower():
                return True
    return False


async def check_dns_txt(host: str, token: str) -> bool:
    def _resolve() -> bool:
        try:
            import dns.resolver  # type: ignore

            answers = dns.resolver.resolve(f"_apimon.{host}", "TXT", lifetime=4.0)
            for record in answers:
                text = record.to_text().strip('"')
                if token in text:
                    return True
        except Exception:
            return False
        return False

    return await asyncio.to_thread(_resolve)
