import gzip
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SDK_PATH = Path(__file__).resolve().parents[2] / "sdks" / "python"
if str(SDK_PATH) not in sys.path:
    sys.path.insert(0, str(SDK_PATH))

from apimon_sdk import (  # noqa: E402
    APIMonClient,
    APIMonMiddleware,
    APIMonWSGIMiddleware,
    normalize_route_pattern,
    redact_body,
    redact_headers,
)


class IngestCapture(BaseHTTPRequestHandler):
    batches: list = []

    def log_message(self, *args):
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        data = gzip.decompress(raw) if self.headers.get("Content-Encoding") == "gzip" else raw
        type(self).batches.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "payload": json.loads(data),
            }
        )
        body = b'{"accepted":0,"duplicate":false}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def ingest_server():
    IngestCapture.batches = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), IngestCapture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _records_from(batches: list) -> list[dict]:
    return [record for batch in batches for record in batch["payload"]["records"]]


def test_route_patterns_strip_ids_and_query_strings():
    assert normalize_route_pattern("/api/users/12345?expand=true") == "/api/users/{id}"
    assert normalize_route_pattern("/api/users/550e8400-e29b-41d4-a716-446655440000") == "/api/users/{id}"
    assert normalize_route_pattern("/api/users/{user_id}") == "/api/users/{user_id}"
    assert normalize_route_pattern("/api/users/:id") == "/api/users/{id}"
    assert normalize_route_pattern("/api/books/<int:id>") == "/api/books/{id}"
    assert normalize_route_pattern("https://api.example.com/orders/42") == "/orders/{id}"
    assert normalize_route_pattern("/health") == "/health"


def test_redaction_removes_secrets_and_card_numbers():
    headers = redact_headers(
        {"Authorization": "Bearer abc123", "Cookie": "session=xyz", "X-API-Key": "secret", "X-Request-Id": "req-1"}
    )
    assert headers["Authorization"] == "[REDACTED]"
    assert headers["Cookie"] == "[REDACTED]"
    assert headers["X-API-Key"] == "[REDACTED]"
    assert headers["X-Request-Id"] == "req-1"
    body = redact_body(
        {
            "email": "a@example.com",
            "password": "hunter2",
            "nested": {"access_token": "tok", "card_number": "4111 1111 1111 1111", "cvv": "123"},
            "note": "Bearer supersecretvalue 4111111111111111",
            "items": [{"api_key": "k"}],
        }
    )
    assert body["password"] == "[REDACTED]"
    assert body["nested"]["access_token"] == "[REDACTED]"
    assert body["nested"]["card_number"] == "[REDACTED]"
    assert body["nested"]["cvv"] == "[REDACTED]"
    assert "supersecretvalue" not in body["note"]
    assert "4111111111111111" not in body["note"]
    assert body["items"][0]["api_key"] == "[REDACTED]"
    assert body["email"] == "a@example.com"


def test_fastapi_middleware_delivers_batches_with_route_patterns(ingest_server: str):
    client = APIMonClient(
        "apm_test_key",
        endpoint=ingest_server,
        app_name="orders-api",
        framework="fastapi",
        ignore_paths=["/health"],
        flush_interval=0.15,
        batch_size=2,
        timeout=1.0,
        max_retries=0,
    )
    app = FastAPI()
    app.add_middleware(APIMonMiddleware, client=client)

    @app.get("/users/{user_id}")
    def get_user(user_id: str):
        return {"id": user_id}

    @app.get("/health")
    def health():
        return {"ok": True}

    with TestClient(app) as test_client:
        assert test_client.get("/users/12345?expand=true").status_code == 200
        assert test_client.get("/users/550e8400-e29b-41d4-a716-446655440000").status_code == 200
        assert test_client.get("/health").status_code == 200
    client.flush(timeout=3.0)
    client.close(timeout=2.0)

    batches = [batch for batch in IngestCapture.batches if batch["path"] == "/ingest/v1/batch"]
    assert batches, "SDK did not deliver any batch"
    assert all(batch["headers"]["x-api-key"] == "apm_test_key" for batch in batches)
    assert all(batch["headers"]["content-encoding"] == "gzip" for batch in batches)
    # Heartbeat batch lists the app before any request arrives.
    assert any(batch["payload"]["records"] == [] for batch in batches)
    records = _records_from(batches)
    assert len(records) == 2
    assert {record["route"] for record in records} == {"/users/{user_id}"}
    assert all(record["method"] == "GET" and record["status_code"] == 200 for record in records)
    assert all(record["duration_ms"] >= 0 for record in records)
    assert all(record["request_size"] >= 0 and record["trace_id"] is None for record in records)
    payload_client = batches[0]["payload"]["client"]
    assert payload_client["app_name"] == "orders-api"
    assert payload_client["language"] == "python"
    assert payload_client["framework"] == "fastapi"
    assert payload_client["sdk_version"] == "1.0.0"
    assert all(record["route"] != "/health" for record in records)


def test_wsgi_middleware_for_flask_and_django(ingest_server: str):
    def simple_wsgi(environ, start_response):
        start_response("201 Created", [("Content-Type", "application/json")])
        yield b'{"created":'
        yield b"true}"

    client = APIMonClient("apm_wsgi_key", endpoint=ingest_server, app_name="flask-api", framework="flask", flush_interval=0.1, timeout=1.0, max_retries=0)
    wrapped = APIMonWSGIMiddleware(simple_wsgi, client=client)
    captured_status = {}

    def start_response(status, headers, exc_info=None):
        captured_status["status"] = status

    environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/orders/9876", "CONTENT_LENGTH": "12"}
    body = b"".join(wrapped(environ, start_response))
    assert body == b'{"created":true}'
    assert captured_status["status"] == "201 Created"
    client.flush(timeout=2.0)
    client.close(timeout=2.0)
    records = _records_from(IngestCapture.batches)
    assert len(records) == 1
    record = records[0]
    assert record["method"] == "POST"
    assert record["route"] == "/orders/{id}"
    assert record["status_code"] == 201
    assert record["request_size"] == 12
    assert record["response_size"] == len(body)


def test_zero_sampling_and_ignore_paths_drop_records_without_raising(ingest_server: str):
    client = APIMonClient("apm_sampling", endpoint=ingest_server, sampling_rate=0.0, ignore_paths=["/internal"], flush_interval=0.1, timeout=1.0, max_retries=0)
    client.record(method="GET", route="/users/1", status_code=200, duration_ms=12.0)
    client.record(method="GET", route="/internal/metrics", status_code=200, duration_ms=12.0)
    client.flush(timeout=0.3)
    client.close(timeout=2.0)
    assert _records_from(IngestCapture.batches) == []


def test_queue_is_bounded_and_drops_silently_when_full():
    client = APIMonClient(
        "apm_full",
        endpoint="http://127.0.0.1:1/ingest/v1/batch",
        max_queue_size=2,
        flush_interval=10.0,
        timeout=0.2,
        max_retries=0,
    )
    for index in range(12):
        client.record(method="GET", route=f"/items/{index}", status_code=200, duration_ms=5.0)
    assert client.dropped_count >= 8
    client.close(timeout=1.0)


def test_unreachable_apimon_never_raises(ingest_server: str):
    client = APIMonClient("apm_offline", endpoint="http://127.0.0.1:1", timeout=0.2, max_retries=0, flush_interval=0.1)
    client.record(method="GET", route="/anything", status_code=200, duration_ms=1.0)
    client.flush(timeout=0.4)
    client.close(timeout=1.0)
    assert client._thread.is_alive() is False  # noqa: SLF001


def test_capture_headers_and_body_is_redacted_and_off_by_default(ingest_server: str):
    default_client = APIMonClient("apm_no_capture", endpoint=ingest_server, flush_interval=0.1, timeout=1.0, max_retries=0)
    default_client.record(method="POST", route="/login", status_code=200, duration_ms=4.0, headers={"Authorization": "Bearer abc"}, body={"password": "secret"})
    default_client.flush(timeout=2.0)
    default_client.close(timeout=2.0)
    record = _records_from(IngestCapture.batches)[-1]
    assert "captured_headers" not in record
    assert "captured_body" not in record

    capture_client = APIMonClient("apm_capture", endpoint=ingest_server, flush_interval=0.1, timeout=1.0, max_retries=0, capture_headers=True, capture_body=True)
    capture_client.record(method="POST", route="/login", status_code=200, duration_ms=4.0, headers={"Authorization": "Bearer abc", "X-Safe": "yes"}, body={"password": "secret", "email": "a@b.com"})
    capture_client.flush(timeout=2.0)
    capture_client.close(timeout=2.0)
    record = _records_from(IngestCapture.batches)[-1]
    assert record["captured_headers"]["Authorization"] == "[REDACTED]"
    assert record["captured_headers"]["X-Safe"] == "yes"
    assert record["captured_body"]["password"] == "[REDACTED]"
    assert record["captured_body"]["email"] == "a@b.com"


def test_missing_api_key_is_rejected_at_construction():
    with pytest.raises(ValueError):
        APIMonClient("")
    time.sleep(0.01)
