from __future__ import annotations

import re

from apimon.scanner.extractors_common import (
    dedupe_candidates,
    join_route,
    line_number,
    normalize_path,
    path_parameters,
)
from apimon.scanner.models import EndpointCandidate, SourceFile


def _candidate(method: str, path: str, file: SourceFile, line: int, framework: str, **kwargs) -> EndpointCandidate:  # type: ignore[no-untyped-def]
    return EndpointCandidate(
        method=method,
        path=path,
        parameters=path_parameters(path),
        source_file=file.rel_path,
        source_line=line,
        framework=framework,
        confidence=kwargs.pop("confidence", "medium"),
        source_origin=kwargs.pop("source_origin", "code"),
        **kwargs,
    )


# --------------------------------------------------------------------------- Laravel

def _find_matching_brace(text: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return len(text) - 1


def _parse_laravel_block(
    block: str,
    file: SourceFile,
    original_text: str,
    block_offset: int,
    prefix: str,
    candidates: list[EndpointCandidate],
) -> None:
    masked = list(block)
    group_re = re.compile(
        r"Route::(?:prefix\(\s*['\"]([^'\"]+)['\"]\s*\)\s*->group\(\s*|group\(\s*\[\s*['\"]prefix['\"]\s*=>\s*['\"]([^'\"]+)['\"]\s*\]\s*\)\s*,?\s*)function\s*\([^)]*\)\s*(?:use\s*\([^)]*\)\s*)?\{"
    )
    for match in group_re.finditer(block):
        open_brace = match.end() - 1
        close_brace = _find_matching_brace(block, open_brace)
        inner_prefix = match.group(1) or match.group(2) or ""
        inner = block[open_brace + 1 : close_brace]
        _parse_laravel_block(
            inner,
            file,
            original_text,
            block_offset + open_brace + 1,
            join_route(prefix, inner_prefix),
            candidates,
        )
        for index in range(match.start(), min(len(masked), close_brace + 2)):
            if masked[index] != "\n":
                masked[index] = " "
    visible = "".join(masked)
    for match in re.finditer(r"Route::(apiResource|resource)\(\s*['\"]([^'\"]+)['\"]", visible):
        resource = match.group(2).strip("/")
        base = join_route(prefix, resource)
        detail = join_route(base, "{id}")
        line = line_number(original_text, block_offset + match.start())
        tags = [resource]
        for method in ("GET", "POST"):
            candidates.append(_candidate(method, base, file, line, "laravel", tags=tags))
        for method in ("GET", "PUT", "PATCH", "DELETE"):
            candidates.append(_candidate(method, detail, file, line, "laravel", tags=tags))
    for match in re.finditer(r"Route::(get|post|put|patch|delete|options)\(\s*['\"]([^'\"]+)['\"]", visible):
        path = join_route(prefix, match.group(2))
        line = line_number(original_text, block_offset + match.start())
        candidates.append(
            _candidate(match.group(1).upper(), path, file, line, "laravel", tags=[path.strip("/").split("/")[0]])
        )


def _extract_laravel(file: SourceFile) -> list[EndpointCandidate]:
    if "Route::" not in file.text:
        return []
    candidates: list[EndpointCandidate] = []
    _parse_laravel_block(file.text, file, file.text, 0, "", candidates)
    return candidates


# --------------------------------------------------------------------------- Spring

def extract_spring(file: SourceFile) -> list[EndpointCandidate]:
    text = file.text
    if not any(marker in text for marker in ("@RestController", "@Controller", "@RequestMapping", "@GetMapping")):
        return []
    class_match = re.search(r"\bclass\s+[A-Za-z_]\w*[^{]*\{", text)
    prefix = ""
    body_start = 0
    if class_match:
        header = text[: class_match.start()]
        mapping = re.search(r"@RequestMapping\(\s*(?:value\s*=\s*)?(?:\[\s*)?['\"]([^'\"]*)['\"]", header)
        if mapping:
            prefix = mapping.group(1)
        body_start = class_match.end()
    body = text[body_start:]
    candidates: list[EndpointCandidate] = []
    pattern = re.compile(
        r"@(Get|Post|Put|Patch|Delete)Mapping(?:\s*\(([^)]*)\))?|@RequestMapping\s*\(([^)]*)\)",
        flags=re.DOTALL,
    )
    for match in pattern.finditer(body):
        absolute = body_start + match.start()
        if match.group(1):
            methods = [match.group(1).upper()]
            args = match.group(2) or ""
            literal = re.search(r"['\"]([^'\"]*)['\"]", args)
            route = literal.group(1) if literal else ""
        else:
            args = match.group(3) or ""
            method_match = re.search(r"RequestMethod\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)", args)
            methods = [method_match.group(1)] if method_match else ["GET"]
            literal = re.search(r"['\"]([^'\"]*)['\"]", args)
            route = literal.group(1) if literal else ""
        path = join_route(prefix, route)
        tags = [prefix.strip("/").split("/")[-1]] if prefix.strip("/") else []
        for method in methods:
            candidates.append(
                _candidate(method, path, file, line_number(text, absolute), "spring", tags=tags, confidence="high")
            )
    return candidates


# --------------------------------------------------------------------------- Go

def extract_go(files: list[SourceFile], stack: list[str]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    framework = next((fw for fw in ("gin", "echo", "chi", "fiber") if fw in stack), "go")
    for file in files:
        if not file.rel_path.endswith(".go"):
            continue
        text = file.text
        groups: dict[str, str] = {}
        for match in re.finditer(r"([A-Za-z_]\w*)\s*:?=\s*([A-Za-z_]\w*)\.Group\(\s*\"([^\"]+)\"", text):
            groups[match.group(1)] = join_route(groups.get(match.group(2), ""), match.group(3))
        for match in re.finditer(
            r"([A-Za-z_]\w*)\.(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|Get|Post|Put|Patch|Delete|Head|Options)\(\s*\"([^\"]+)\"",
            text,
        ):
            variable = match.group(1)
            if variable in {"http", "client", "c"}:
                continue
            method = match.group(2).upper()
            path = join_route(groups.get(variable, ""), match.group(3))
            candidates.append(
                _candidate(method, path, file, line_number(text, match.start()), framework, tags=[framework])
            )
        if "http.HandleFunc(" in text:
            for match in re.finditer(r"http\.HandleFunc\(\s*\"([^\"]+)\"", text):
                path = normalize_path(match.group(1))
                candidates.append(
                    _candidate("GET", path, file, line_number(text, match.start()), "net/http", tags=["net/http"])
                )
    return candidates


# --------------------------------------------------------------------------- Ruby

def extract_ruby(files: list[SourceFile], stack: list[str]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        if not file.rel_path.endswith(".rb"):
            continue
        text = file.text
        is_routes = "routes.draw" in text or file.rel_path.endswith("routes.rb") or "sinatra" in text.lower() or "sinatra" in stack
        if not is_routes:
            continue
        framework = "sinatra" if ("sinatra" in text.lower() or ("sinatra" in stack and "rails" not in stack)) else "rails"
        if framework == "sinatra" and "routes.draw" in text:
            framework = "rails"
        prefix_stack: list[tuple[int, str]] = []
        for line_no, raw_line in enumerate(text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(raw_line) - len(raw_line.lstrip())
            if stripped == "end":
                while prefix_stack and prefix_stack[-1][0] >= indent:
                    prefix_stack.pop()
                continue
            ns_match = re.match(r"^(?:namespace|scope)\s+(?:path:\s*)?[:'\"]([^'\"]+)['\"]?.*\bdo\b", stripped)
            if ns_match:
                prefix_stack.append((indent, ns_match.group(1)))
                continue
            base_prefix = "/" + "/".join(item[1].strip("/") for item in prefix_stack) if prefix_stack else ""
            route_match = re.match(r"^(get|post|put|patch|delete)\s+['\"]([^'\"]+)['\"]", stripped)
            if route_match:
                path = join_route(base_prefix, route_match.group(2))
                candidates.append(
                    _candidate(route_match.group(1).upper(), path, file, line_no, framework, tags=["rails"] if framework == "rails" else ["sinatra"])
                )
                continue
            res_match = re.match(r"^resources\s+:([A-Za-z_]\w*)", stripped)
            if res_match and framework == "rails":
                resource = res_match.group(1)
                base = join_route(base_prefix, resource)
                detail = join_route(base, "{id}")
                only_part = re.search(r"only:\s*\[([^\]]*)\]", stripped)
                allowed = set(re.findall(r":(\w+)", only_part.group(1))) if only_part else {"index", "create", "show", "update", "destroy"}
                mapping = {
                    "index": ("GET", base),
                    "create": ("POST", base),
                    "show": ("GET", detail),
                    "update": ("PATCH", detail),
                    "destroy": ("DELETE", detail),
                }
                for action_name, (method, path) in mapping.items():
                    if action_name in allowed:
                        candidates.append(_candidate(method, path, file, line_no, "rails", tags=[resource]))
                if "update" in allowed:
                    candidates.append(_candidate("PUT", detail, file, line_no, "rails", tags=[resource]))
    return candidates


# --------------------------------------------------------------------------- ASP.NET

def extract_aspnet(files: list[SourceFile]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        if not file.rel_path.endswith(".cs"):
            continue
        text = file.text
        for match in re.finditer(r"\.Map(Get|Post|Put|Patch|Delete)\(\s*\"([^\"]+)\"", text):
            path = normalize_path(match.group(2))
            candidates.append(
                _candidate(match.group(1).upper(), path, file, line_number(text, match.start()), "aspnet", tags=["aspnet"])
            )
        class_match = re.search(r"\[ApiController\][\s\S]{0,800}?\bclass\s+([A-Za-z_]\w*)Controller\b[^{]*\{", text)
        if not class_match:
            continue
        controller = class_match.group(1)
        header = text[: class_match.start()]
        route_attr = re.search(r"\[Route\(\s*\"([^\"]+)\"", header)
        prefix = route_attr.group(1).replace("[controller]", controller.lower()) if route_attr else f"api/{controller.lower()}"
        body = text[class_match.end() :]
        attr_re = re.compile(r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\s*\"([^\"]*)\"\s*\))?\]")
        for match in attr_re.finditer(body):
            method = match.group(1).upper()
            route = match.group(2) or ""
            path = join_route(prefix, route)
            candidates.append(
                _candidate(method, path, file, line_number(text, class_match.end() + match.start()), "aspnet", tags=[controller.lower()])
            )
    return candidates


# --------------------------------------------------------------------------- Rust

def _matching_paren(text: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return len(text) - 1


def extract_rust(files: list[SourceFile]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    method_words = "get|post|put|patch|delete|head|options"
    for file in files:
        if not file.rel_path.endswith(".rs"):
            continue
        text = file.text
        for match in re.finditer(r"#\[(get|post|put|patch|delete|head)\(\s*\"([^\"]+)\"\s*\)\]", text):
            path = normalize_path(match.group(2))
            candidates.append(
                _candidate(match.group(1).upper(), path, file, line_number(text, match.start()), "actix", tags=["actix"])
            )
        for route_match in re.finditer(r"\.route\(", text):
            open_index = route_match.end() - 1
            close_index = _matching_paren(text, open_index)
            inside = text[open_index + 1 : close_index]
            path_match = re.match(r"\s*\"([^\"]+)\"\s*,\s*(.*)", inside, flags=re.DOTALL)
            if not path_match:
                continue
            path = normalize_path(path_match.group(1))
            handlers = path_match.group(2)
            methods: list[str] = []
            for method_match in re.finditer(rf"\b({method_words})\s*\(", handlers):
                method = method_match.group(1).upper()
                if method not in methods:
                    methods.append(method)
            for method in methods:
                candidates.append(
                    _candidate(method, path, file, line_number(text, route_match.start()), "axum", tags=["axum"])
                )
    return candidates


# --------------------------------------------------------------------------- PHP (Slim / Symfony)

def extract_php_other(files: list[SourceFile]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        if not file.rel_path.endswith(".php"):
            continue
        text = file.text
        if "Route::" in text:
            continue  # Laravel is handled separately
        for match in re.finditer(
            r"\$[A-Za-z_]\w*\s*->\s*(get|post|put|patch|delete|options|map)\s*\(\s*(?:\[([^\]]*)\]\s*,\s*)?['\"]([^'\"]+)['\"]",
            text,
        ):
            kind = match.group(1)
            if kind == "map":
                methods = [m.upper() for m in re.findall(r"['\"]([A-Za-z]+)['\"]", match.group(2) or "")]
            else:
                methods = [kind.upper()]
            path = normalize_path(match.group(3))
            for method in methods:
                candidates.append(
                    _candidate(method, path, file, line_number(text, match.start()), "slim", tags=["slim"])
                )
        for match in re.finditer(r"#\[Route\(\s*['\"]([^'\"]+)['\"]([^\]]*)\]", text):
            args = match.group(2)
            methods_match = re.search(r"methods\s*:\s*\[([^\]]*)\]", args)
            methods = [m.upper() for m in re.findall(r"['\"]([A-Za-z]+)['\"]", methods_match.group(1))] if methods_match else ["GET"]
            path = normalize_path(match.group(1))
            for method in methods:
                candidates.append(
                    _candidate(method, path, file, line_number(text, match.start()), "symfony", tags=["symfony"])
                )
    return candidates


def extract_other(files: list[SourceFile], stack: list[str]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        normalized = file.rel_path.replace("\\", "/")
        if normalized.endswith(".php") and "Route::" in file.text:
            candidates.extend(_extract_laravel(file))
        elif normalized.endswith((".java", ".kt")):
            candidates.extend(extract_spring(file))
    candidates.extend(extract_go(files, stack))
    candidates.extend(extract_ruby(files, stack))
    candidates.extend(extract_aspnet(files))
    candidates.extend(extract_rust(files))
    candidates.extend(extract_php_other(files))
    return dedupe_candidates(candidates)
