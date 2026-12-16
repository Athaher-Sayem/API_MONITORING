import json
from pathlib import Path

from apimon.scanner.pipeline import scan_repository

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "scanner"


def pairs(result):
    return {(e.method, e.path) for e in result.endpoints}


def test_openapi_is_primary_source_with_high_confidence():
    result = scan_repository(str(FIXTURES / "openapi"))
    by_key = {(e.method, e.path): e for e in result.endpoints}
    assert ("GET", "/payments") in by_key
    assert ("POST", "/payments") in by_key
    assert ("GET", "/payments/{payment_id}") in by_key
    get_payments = by_key[("GET", "/payments")]
    assert get_payments.confidence == "high"
    assert get_payments.framework == "openapi"
    assert any(p["name"] == "limit" and p["in"] == "query" for p in get_payments.parameters)
    assert "payments" in get_payments.tags
    assert by_key[("POST", "/payments")].auth_required is True
    assert result.base_url_hint == "https://api.acme.test"


def test_openapi_v2_and_json(tmp_path: Path):
    spec = {
        "swagger": "2.0",
        "basePath": "/v2",
        "info": {"title": "Legacy", "version": "1"},
        "paths": {"/widgets": {"get": {"summary": "List widgets", "responses": {"200": {"description": "ok"}}}}},
    }
    (tmp_path / "swagger.json").write_text(json.dumps(spec), encoding="utf-8")
    result = scan_repository(str(tmp_path))
    assert ("GET", "/v2/widgets") in pairs(result)


def test_postman_collection(tmp_path: Path):
    collection = {
        "info": {"name": "Shop", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
        "item": [
            {
                "name": "Orders",
                "item": [
                    {
                        "name": "List orders",
                        "request": {
                            "method": "GET",
                            "url": {"raw": "https://api.shop.test/orders?status=open", "path": ["orders"]},
                            "description": "List all orders",
                        },
                    },
                    {
                        "name": "Create order",
                        "request": {"method": "POST", "url": {"raw": "https://api.shop.test/orders"}, "auth": {"type": "bearer"}},
                    },
                ],
            }
        ],
    }
    (tmp_path / "collection.postman_collection.json").write_text(json.dumps(collection), encoding="utf-8")
    result = scan_repository(str(tmp_path))
    assert {("GET", "/orders"), ("POST", "/orders")} <= pairs(result)
    created = next(e for e in result.endpoints if e.method == "POST")
    assert created.auth_required is True
    assert created.confidence == "high"


def test_graphql_schema_emits_post_graphql_endpoint(tmp_path: Path):
    (tmp_path / "schema.graphql").write_text(
        "type Query { users: [User] user(id: ID!): User }\ntype Mutation { createUser(name: String!): User }\n",
        encoding="utf-8",
    )
    result = scan_repository(str(tmp_path))
    endpoints = list(result.endpoints)
    assert len(endpoints) == 1
    assert (endpoints[0].method, endpoints[0].path) == ("POST", "/graphql")
    assert "users" in endpoints[0].description
    assert "createUser" in endpoints[0].description


def test_http_files_and_api_blueprint(tmp_path: Path):
    (tmp_path / "requests.http").write_text(
        '### health\nGET https://api.example.com/health\n\nPOST https://api.example.com/items\nContent-Type: application/json\n',
        encoding="utf-8",
    )
    (tmp_path / "api.apib").write_text(
        "FORMAT: 1A\n# Shop API\n## Products [/products]\n### List products [GET]\n### Create product [POST]\n",
        encoding="utf-8",
    )
    result = scan_repository(str(tmp_path))
    found = pairs(result)
    assert {("GET", "/health"), ("POST", "/items"), ("GET", "/products"), ("POST", "/products")} <= found
    assert all(e.confidence == "high" for e in result.endpoints)
