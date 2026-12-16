from __future__ import annotations

import re

from apimon.scanner.models import ContextInfo, SourceFile, StackInfo

EXTENSION_LANGUAGES = {
    ".py": "python",
    ".js": "node",
    ".jsx": "node",
    ".mjs": "node",
    ".cjs": "node",
    ".ts": "node",
    ".tsx": "node",
    ".php": "php",
    ".java": "java",
    ".kt": "kotlin",
    ".go": "go",
    ".rb": "ruby",
    ".cs": "csharp",
    ".rs": "rust",
}

MANIFEST_NAMES = {
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "composer.json",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "go.mod",
    "Gemfile",
    "Cargo.toml",
}


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def detect_stack(files: list[SourceFile]) -> StackInfo:
    stack: list[str] = []
    languages: list[str] = []
    manifests: list[str] = []

    for file in files:
        name = file.rel_path.rsplit("/", 1)[-1]
        ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext in EXTENSION_LANGUAGES:
            _add(languages, EXTENSION_LANGUAGES[ext])
        text = file.text
        lower = text.lower()
        is_manifest = name in MANIFEST_NAMES or name.endswith(".csproj")
        if is_manifest:
            manifests.append(file.rel_path)
        if name == "package.json":
            if "@nestjs/" in lower:
                _add(stack, "nestjs")
            if '"next"' in lower:
                _add(stack, "nextjs")
            if '"express"' in lower:
                _add(stack, "express")
            if '"fastify"' in lower:
                _add(stack, "fastify")
            if '"koa"' in lower:
                _add(stack, "koa")
            if "@hapi/hapi" in lower:
                _add(stack, "hapi")
        elif name in {"requirements.txt", "pyproject.toml"}:
            if "fastapi" in lower:
                _add(stack, "fastapi")
            if "flask" in lower:
                _add(stack, "flask")
            if "djangorestframework" in lower:
                _add(stack, "drf")
            if "django" in lower and "djangorestframework" not in lower:
                _add(stack, "django")
            if "starlette" in lower and "fastapi" not in lower:
                _add(stack, "starlette")
        elif name == "composer.json":
            if "laravel/framework" in lower:
                _add(stack, "laravel")
            if "symfony/" in lower:
                _add(stack, "symfony")
            if "slim/slim" in lower:
                _add(stack, "slim")
        elif name in {"pom.xml", "build.gradle", "build.gradle.kts"}:
            if "spring-boot" in lower or "org.springframework" in lower:
                _add(stack, "spring")
        elif name == "go.mod":
            if "gin-gonic/gin" in lower:
                _add(stack, "gin")
            if "labstack/echo" in lower:
                _add(stack, "echo")
            if "go-chi/chi" in lower:
                _add(stack, "chi")
            if "gofiber/fiber" in lower:
                _add(stack, "fiber")
            if not any(s in stack for s in ("gin", "echo", "chi", "fiber")):
                _add(stack, "net/http")
        elif name == "Gemfile":
            if "rails" in lower:
                _add(stack, "rails")
            if "sinatra" in lower:
                _add(stack, "sinatra")
        elif name.endswith(".csproj"):
            _add(stack, "aspnet")
        elif name == "Cargo.toml":
            if "actix-web" in lower:
                _add(stack, "actix")
            if "axum" in lower:
                _add(stack, "axum")
        if not is_manifest:
            if "@Controller(" in text or "@nestjs/common" in text:
                _add(stack, "nestjs")
            if re.search(r"APIRouter\(|FastAPI\(", text):
                _add(stack, "fastapi")
            if "Blueprint(" in text and "flask" in lower:
                _add(stack, "flask")
            if "DefaultRouter" in text or "rest_framework" in lower:
                _add(stack, "drf")
            if file.rel_path.startswith("config/routes") and "Rails.application.routes" in text:
                _add(stack, "rails")
            if file.rel_path.startswith("routes/api.php") and "Route::" in text:
                _add(stack, "laravel")
            if "@RestController" in text or "@RequestMapping" in text:
                _add(stack, "spring")
            if "axum::" in lower or "Router::new().route" in text:
                _add(stack, "axum")
            if "#[get(" in text or "actix_web" in lower:
                _add(stack, "actix")
            if "MapGet(" in text or "MapPost(" in text:
                _add(stack, "aspnet")
            if "server.route(" in lower:
                _add(stack, "hapi")
            if "fastify" in lower:
                _add(stack, "fastify")
    if any(f.rel_path.startswith(("pages/api/", "app/api/")) for f in files):
        _add(stack, "nextjs")
    return StackInfo(stack=stack, languages=languages, manifests=manifests)


_URL_RE = re.compile(r"https?://[^\s)\]}>'\"`]+")
_IGNORED_URL_PARTS = ("github.com", "shields.io", "badgen.net", "w3.org", "opensource.org", "schema.org")


def extract_context(files: list[SourceFile]) -> ContextInfo:
    info = ContextInfo()
    tables: list[str] = []
    health_paths: list[str] = []
    for file in files:
        name = file.rel_path.rsplit("/", 1)[-1].lower()
        text = file.text
        # Base URL hints
        if file.rel_path.lower().startswith("readme"):
            for match in _URL_RE.finditer(text):
                url = match.group(0).rstrip(".,;")
                if any(part in url for part in _IGNORED_URL_PARTS):
                    continue
                if info.base_url_hint is None:
                    info.base_url_hint = url
                    break
        if name in {".env.example", ".env.sample", "env.example"} or name.startswith(".env"):
            env_match = re.search(r"(?im)^(?:[A-Z0-9_]*BASE_URL|APP_URL|API_URL|PUBLIC_URL)\s*=\s*(https?://\S+)", text)
            if env_match and info.base_url_hint is None:
                info.base_url_hint = env_match.group(1).strip()
        # Health paths in source code
        for match in re.finditer(r"['\"`](/(?:healthz?|readyz?|livez?|ping|status))['\"`]", text):
            candidate = match.group(1)
            if candidate not in health_paths:
                health_paths.append(candidate)
        # Database tables from migrations and ORM models
        for pattern in (
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?",
            r"__tablename__\s*=\s*[\"'](\w+)[\"']",
            r"Schema::create\(\s*[\"'](\w+)[\"']",
            r"(?m)^\s*model\s+(\w+)\s*\{",
        ):
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                table = match.group(1).lower()
                if table not in tables and table not in {"table", "base"}:
                    tables.append(table)
    info.health_paths = health_paths[:20]
    info.tables = tables[:200]
    return info
