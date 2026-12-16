from pathlib import Path

import pytest

from apimon.scanner.pipeline import scan_repository

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "scanner"


def pairs(result):
    return {(e.method, e.path) for e in result.endpoints}


CORE_CASES = [
    (
        "express",
        {
            ("GET", "/health"),
            ("GET", "/api/users"),
            ("POST", "/api/users"),
            ("GET", "/api/users/{id}"),
        },
    ),
    (
        "fastapi",
        {
            ("GET", "/api/v1/items"),
            ("POST", "/api/v1/items"),
            ("GET", "/api/v1/items/{item_id}"),
        },
    ),
    (
        "nestjs",
        {("GET", "/cats"), ("GET", "/cats/{id}"), ("POST", "/cats")},
    ),
    (
        "flask",
        {
            ("GET", "/v1/api/books"),
            ("POST", "/v1/api/books"),
            ("GET", "/v1/api/books/{id}"),
        },
    ),
    (
        "drf",
        {
            ("GET", "/api/orders/"),
            ("POST", "/api/orders/"),
            ("GET", "/api/orders/{id}/"),
            ("PUT", "/api/orders/{id}/"),
            ("PATCH", "/api/orders/{id}/"),
            ("DELETE", "/api/orders/{id}/"),
            ("GET", "/health/"),
        },
    ),
    (
        "laravel",
        {
            ("GET", "/v1/orders"),
            ("POST", "/v1/orders"),
            ("GET", "/v1/products"),
            ("POST", "/v1/products"),
            ("GET", "/v1/products/{id}"),
            ("PUT", "/v1/products/{id}"),
            ("PATCH", "/v1/products/{id}"),
            ("DELETE", "/v1/products/{id}"),
        },
    ),
    (
        "spring",
        {
            ("GET", "/api/orders"),
            ("GET", "/api/orders/{id}"),
            ("POST", "/api/orders"),
            ("DELETE", "/api/orders/{id}"),
        },
    ),
]


@pytest.mark.parametrize("fixture_name,expected", CORE_CASES)
def test_core_framework_extractors(fixture_name, expected):
    result = scan_repository(str(FIXTURES / fixture_name))
    assert expected <= pairs(result), f"missing: {expected - pairs(result)}"
    assert result.files_scanned > 0
    assert all(e.source_file for e in result.endpoints)
    assert all(e.confidence in {"high", "medium", "low"} for e in result.endpoints)


def test_fastapi_detects_auth_dependency_and_prefix_tags():
    result = scan_repository(str(FIXTURES / "fastapi"))
    item = next(e for e in result.endpoints if (e.method, e.path) == ("GET", "/api/v1/items/{item_id}"))
    assert item.auth_required is True
    assert "items" in item.tags
    assert item.framework == "fastapi"


def test_express_reports_stack_and_confidence():
    result = scan_repository(str(FIXTURES / "express"))
    assert "express" in result.stack
    assert "node" in result.languages
    assert any(e.confidence == "medium" for e in result.endpoints)


def _write(root: Path, rel: str, content: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_remaining_framework_extractors(tmp_path: Path):
    # Fastify
    repo = tmp_path / "fastify"
    _write(repo, "package.json", '{"dependencies": {"fastify": "^4.0.0"}}')
    _write(repo, "server.js", "const fastify = require('fastify')();\nfastify.get('/fast', h);\nfastify.post('/fast', h);\n")
    assert {("GET", "/fast"), ("POST", "/fast")} <= pairs(scan_repository(str(repo)))

    # Next.js API routes
    repo = tmp_path / "nextjs"
    _write(repo, "package.json", '{"dependencies": {"next": "^14.0.0"}}')
    _write(repo, "pages/api/health.ts", "export default function handler(req, res) {}")
    _write(repo, "app/api/users/[id]/route.ts", "export async function GET() {}\nexport async function DELETE() {}\n")
    assert {("GET", "/api/health"), ("GET", "/api/users/{id}"), ("DELETE", "/api/users/{id}")} <= pairs(scan_repository(str(repo)))

    # Go Gin with groups
    repo = tmp_path / "gin"
    _write(repo, "go.mod", "module example.com/shop\n\nrequire github.com/gin-gonic/gin v1.9.0\n")
    _write(
        repo,
        "main.go",
        'package main\nfunc main() {\n r := gin.Default()\n api := r.Group("/api")\n api.GET("/users", listUsers)\n api.POST("/users", createUser)\n r.GET("/healthz", health)\n}\n',
    )
    assert {("GET", "/api/users"), ("POST", "/api/users"), ("GET", "/healthz")} <= pairs(scan_repository(str(repo)))

    # Rails
    repo = tmp_path / "rails"
    _write(repo, "Gemfile", "source 'https://rubygems.org'\ngem 'rails', '~> 7.1'\n")
    _write(
        repo,
        "config/routes.rb",
        "Rails.application.routes.draw do\n  get '/status', to: 'health#show'\n  resources :articles\nend\n",
    )
    assert {("GET", "/status"), ("GET", "/articles"), ("POST", "/articles"), ("GET", "/articles/{id}"), ("DELETE", "/articles/{id}")} <= pairs(scan_repository(str(repo)))

    # Axum
    repo = tmp_path / "axum"
    _write(repo, "Cargo.toml", '[package]\nname = "shop"\n[dependencies]\naxum = "0.7"\n')
    _write(repo, "src/main.rs", 'fn main() { let app = Router::new().route("/users", get(list_users).post(create_user)); }')
    assert {("GET", "/users"), ("POST", "/users")} <= pairs(scan_repository(str(repo)))

    # ASP.NET Core
    repo = tmp_path / "aspnet"
    _write(repo, "Shop.csproj", '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>')
    _write(
        repo,
        "Controllers/UsersController.cs",
        '[ApiController]\n[Route("api/[controller]")]\npublic class UsersController : ControllerBase {\n [HttpGet]\n public IActionResult List() => Ok();\n [HttpGet("{id}")]\n public IActionResult Get(int id) => Ok();\n [HttpPost]\n public IActionResult Create() => Ok();\n}\n',
    )
    assert {("GET", "/api/users"), ("GET", "/api/users/{id}"), ("POST", "/api/users")} <= pairs(scan_repository(str(repo)))

    # Slim
    repo = tmp_path / "slim"
    _write(repo, "composer.json", '{"require": {"slim/slim": "^4.0"}}')
    _write(repo, "public/index.php", "<?php\n$app->get('/slim', function($req, $res) {});\n$app->post('/slim', function($req, $res) {});\n")
    assert {("GET", "/slim"), ("POST", "/slim")} <= pairs(scan_repository(str(repo)))

    # Starlette
    repo = tmp_path / "starlette"
    _write(repo, "requirements.txt", "starlette==0.37.0\n")
    _write(repo, "app.py", 'from starlette.routing import Route\nroutes = [Route("/star", endpoint, methods=["GET", "PUT"])]\n')
    assert {("GET", "/star"), ("PUT", "/star")} <= pairs(scan_repository(str(repo)))
