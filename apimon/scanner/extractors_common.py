from __future__ import annotations

import re
from urllib.parse import urlsplit


def normalize_path(path: str) -> str:
    path = (path or "").strip()
    if not path:
        return "/"
    if "://" in path:
        path = urlsplit(path).path or "/"
    if not path.startswith("/"):
        path = "/" + path
    path = re.sub(r"<(?:(?:int|string|uuid|path|float|slug|any):)?([A-Za-z_]\w*)>", r"{\1}", path)
    path = re.sub(r"(?<=/):([A-Za-z_]\w*)", r"{\1}", path)
    path = re.sub(r"\{([A-Za-z_]\w*)(?::[^}]+)?\}", r"{\1}", path)
    path = re.sub(r"\[\.\.\.([A-Za-z_]\w*)\]", r"{\1}", path)
    path = re.sub(r"\[([A-Za-z_]\w*)\]", r"{\1}", path)
    path = re.sub(r"/{2,}", "/", path)
    return path


def join_route(prefix: str, route: str) -> str:
    prefix = (prefix or "").strip()
    route = (route or "").strip()
    if not prefix and not route:
        return "/"
    if not prefix:
        return normalize_path(route)
    if not route or route == "/":
        return normalize_path(prefix)
    return normalize_path(prefix.rstrip("/") + "/" + route.lstrip("/"))


def path_parameters(path: str) -> list[dict]:
    params: list[dict] = []
    seen: set[str] = set()
    for match in re.finditer(r"\{([A-Za-z_]\w*)(?::[^}]+)?\}", path):
        name = match.group(1)
        if name not in seen:
            seen.add(name)
            params.append({"name": name, "in": "path", "required": True})
    return params


def line_number(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def dedupe_candidates(candidates: list) -> list:
    seen: set[tuple[str, str]] = set()
    result = []
    for item in candidates:
        key = (item.method, item.path)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result
