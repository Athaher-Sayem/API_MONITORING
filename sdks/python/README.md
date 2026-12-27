# APIMon Python SDK

Lightweight, non-blocking real-traffic monitoring for FastAPI, Starlette, Flask, and Django.

```bash
pip install "git+https://github.com/Athaher-Sayem/API_MONITORING.git#subdirectory=sdks/python"
```

## FastAPI

```python
from fastapi import FastAPI
from apimon_sdk import init_apimon

app = FastAPI()
apimon = init_apimon(
    app,
    api_key="apm_sdk_...",
    endpoint="https://apimon.example.com",
    app_name="orders-api",
    framework="fastapi",
    ignore_paths=["/health", "/metrics"],
    sampling_rate=1.0,
)
```

## Flask

```python
from flask import Flask
from apimon_sdk import instrument_wsgi

app = instrument_wsgi(
    Flask(__name__),
    api_key="apm_sdk_...",
    endpoint="https://apimon.example.com",
    app_name="orders-api",
    framework="flask",
)
```

## Django

Wrap the WSGI application in `wsgi.py`:

```python
from apimon_sdk import instrument_wsgi
application = instrument_wsgi(get_wsgi_application(), api_key="apm_sdk_...", endpoint="https://apimon.example.com", app_name="orders-api", framework="django")
```

## Guarantees

- Records route **patterns** only (numeric and UUID segments become `{id}`; query strings are stripped).
- Bounded in-memory queue, batched gzip delivery in a background thread, retries with backoff, silent failure.
- Headers and bodies are **not captured** by default. If enabled (`capture_headers=True`, `capture_body=True`), authorization, cookies, passwords, tokens, API keys, card numbers, CVV, and SSN-like keys are redacted.
- Config options: `sampling_rate` (0..1), `ignore_paths`, `max_queue_size` (default 1000), `batch_size` (100), `flush_interval` (2s), `timeout` (3s), `max_retries` (2).
- Blocking is never introduced in the request path; `client.record(...)` drops records when the queue is full.
