from __future__ import annotations

import re
from urllib.parse import urlsplit

_ANGLE_PARAM = re.compile(r"<(?:(?:int|string|uuid|path|float|slug|any):)?([A-Za-z_][A-Za-z0-9_]*)>")
_UUID_OR_HEX = re.compile(r"^(?:[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|[0-9a-fA-F]{12,}|[0-9a-fA-F]{8,})$")
_NUMERIC = re.compile(r"^\d+$")


def normalize_route_pattern(route: str) -> str:
    """Reduce a concrete path to a low-cardinality route pattern (never send raw query strings)."""
    if not route:
        return "/"
    path = urlsplit(route).path if "://" in route else route.split("?", 1)[0].split("#", 1)[0]
    path = _ANGLE_PARAM.sub(lambda match: "{" + match.group(1) + "}", path)
    if not path.startswith("/"):
        path = "/" + path
    segments: list[str] = []
    for segment in path.split("/"):
        if not segment:
            segments.append(segment)
            continue
        if segment.startswith("{") and segment.endswith("}"):
            segments.append(segment)
        elif segment.startswith(":") and len(segment) > 1:
            segments.append("{" + segment[1:] + "}")
        elif _NUMERIC.match(segment) or _UUID_OR_HEX.match(segment):
            segments.append("{id}")
        else:
            segments.append(segment)
    normalized = "/".join(segments) or "/"
    return normalized if normalized.startswith("/") else "/" + normalized
