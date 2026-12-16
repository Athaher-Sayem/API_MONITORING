import logging

from apimon.core.errors import AppError, error_envelope
from apimon.core.logging import SecretRedactionFilter, redact_mapping


def test_error_envelope_shape():
    error = AppError("not_found", "Endpoint not found", status_code=404, details={"id": "x"})
    payload = error_envelope(error, request_id="req-1")
    assert payload == {
        "error": {
            "code": "not_found",
            "message": "Endpoint not found",
            "details": {"id": "x"},
            "request_id": "req-1",
        }
    }


def test_redact_mapping_hides_sensitive_keys_recursively():
    payload = {
        "authorization": "Bearer abc",
        "nested": {"password": "hunter2", "safe": "ok"},
        "items": [{"api_key": "k-123", "cookie": "session=abc"}],
    }
    redacted = redact_mapping(payload)
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["nested"]["password"] == "[REDACTED]"
    assert redacted["nested"]["safe"] == "ok"
    assert redacted["items"][0]["api_key"] == "[REDACTED]"
    assert redacted["items"][0]["cookie"] == "[REDACTED]"


def test_log_filter_redacts_bearer_tokens():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "token=abc123", (), None)
    record.msg = "Authorization: Bearer topsecretvalue"
    SecretRedactionFilter().filter(record)
    assert "topsecretvalue" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()
