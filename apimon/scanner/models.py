from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from apimon.core.errors import AppError


class ScanError(AppError):
    def __init__(self, message: str, *, details: Any = None, code: str = "scan_failed") -> None:
        super().__init__(code, message, status_code=400, details=details)


@dataclass
class SourceLimits:
    max_file_bytes: int = 512 * 1024
    max_total_bytes: int = 50 * 1024 * 1024
    max_files: int = 5000
    max_depth: int = 14
    clone_timeout: int = 120
    max_zip_entries: int = 5000
    max_zip_uncompressed: int = 100 * 1024 * 1024


@dataclass
class SourceFile:
    rel_path: str
    abs_path: str
    size: int
    text: str


@dataclass
class EndpointCandidate:
    method: str
    path: str
    parameters: list[dict[str, Any]] = field(default_factory=list)
    auth_required: bool | None = None
    source_file: str | None = None
    source_line: int | None = None
    framework: str = "generic"
    description: str | None = None
    tags: list[str] = field(default_factory=list)
    confidence: str = "medium"
    related_tables: list[str] = field(default_factory=list)
    source_origin: str = "code"
    service_name: str | None = None
    group_name: str | None = None


@dataclass
class StackInfo:
    stack: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)


@dataclass
class ContextInfo:
    base_url_hint: str | None = None
    health_paths: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)


@dataclass
class SpecParseResult:
    candidates: list[EndpointCandidate] = field(default_factory=list)
    base_url_hint: str | None = None
    service_name: str | None = None
    found_spec: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class ScanResult:
    endpoints: list[EndpointCandidate] = field(default_factory=list)
    stack: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    base_url_hint: str | None = None
    health_paths: list[str] = field(default_factory=list)
    related_tables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files_scanned: int = 0
    files_skipped: int = 0
    service_name: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)
