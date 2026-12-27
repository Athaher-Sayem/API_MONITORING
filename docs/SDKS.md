# Real-Traffic SDKs

The SDKs report request metadata from inside your applications to APIMon. They are non-blocking, use a bounded in-memory queue, send gzipped batches asynchronously, retry with backoff, and fail silently if APIMon is unreachable.

## Install snippets

The SDKs are not published on PyPI, npm or Packagist. Install them from this repository only: a package with the same name in a public registry would not be ours.

1. Open **Real Traffic** in the dashboard for your project.
2. Click **Generate SDK key** (stored hashed; the raw key is shown once).
3. Copy the snippet for Python, Node.js, or Laravel.

| SDK | Package | Frameworks | Source |
|---|---|---|---|
| Python | `pip install "git+https://github.com/Athaher-Sayem/API_MONITORING.git#subdirectory=sdks/python"` | FastAPI, Starlette, Flask, Django (WSGI), plus the low-level client | `sdks/python` |
| Node.js | `npm install ./API_MONITORING/sdks/node` from a clone | Express, Fastify, NestJS | `sdks/node` |
| PHP (single file) | Download `apimon.php` from `/api/v1/sdks/php/apimon.php` or Real Traffic → Plain PHP | Any PHP 7.4+ script or framework (drop-in `apimon_install([...])`) | `apimon/sdk_assets/php/apimon.php` |
| Laravel | Path repository, see [its README](../sdks/php/laravel/README.md) | Laravel 10/11/12 | `sdks/php/laravel` |

The plain-PHP single-file SDK buffers request metadata in the temp directory, flushes batches after the response when `fastcgi_finish_request` / `litespeed_finish_request` is available, re-queues failed sends, strips query strings, and normalizes numeric/UUID path segments to `{id}`.

### Reachability

The snippet's ingest URL must be reachable **from the app server** sending traffic:

- Local development on the same machine: `http://127.0.0.1:8010/ingest/v1/batch` works (the port matches the server CLI port; `APIMON_BASE_URL` overrides it).
- Hosted/remote apps: expose APIMon at a public HTTPS URL (reverse proxy, Cloudflare Tunnel, or a VPS deployment), set `APIMON_BASE_URL=https://monitor.example.com`, restart APIMon, and copy the updated endpoint from the dashboard. `localhost`/`127.0.0.1` cannot be reached from a remote server, and the dashboard shows a warning when the ingest URL is local.

## Data captured

Each record contains:
`timestamp`, `method`, `route` (pattern only), `status_code`, `duration_ms`, `request_size`, `response_size`, optional `error_class`/`error_message`/`trace_id`, and client metadata (`app_name`, `language`, `framework`, `sdk_version`, `sampling_rate`).

- Raw URLs are never sent: query strings are stripped and numeric/UUID segments become `{id}`.
- Headers and bodies are **off by default**. If enabled, authorization, cookies, passwords, tokens, API keys, card numbers, CVV, CVC, SSN, and session fields are redacted before leaving the process.

## Reliability guarantees

- In-memory queue hard cap (`max_queue_size`, default 1000): records are dropped when full, never blocking requests.
- Batch size (default 100), flush interval (default 2s), per-request timeout (3s), and bounded retries (default 2).
- Initial heartbeat lists the SDK client on the dashboard before the first request.
- Sampling (`sampling_rate` 0..1) and `ignore_paths` reduce noise.
- Any internal error is swallowed; monitoring never changes your application's response.

## Ingest API

`POST /ingest/v1/batch`

- Auth: `X-API-Key: apm_sdk_...` (or `Authorization: Bearer ...`)
- Content: JSON, optionally `Content-Encoding: gzip`
- Idempotency: `batch_id` is stored; a retried batch returns `duplicate: true` with `accepted: 0`
- Limits: up to 5,000 records per batch and 5 MB decompressed (configurable via `APIMON_MAX_INGEST_BODY_BYTES`)
- Errors: `400` invalid encoding/JSON, `401` invalid or revoked key, `413` too large, `422` validation, `429` rate limited

```json
{
  "batch_id": "9f0d0c6b0d8e4f1e9d0d0b6e2a1c9c4b",
  "client": {"app_name": "orders-api", "language": "python", "framework": "fastapi", "sdk_version": "1.0.0", "sampling_rate": 1.0},
  "records": [
    {"timestamp": "2026-12-16T12:00:00Z", "method": "GET", "route": "/api/orders/{id}", "status_code": 200, "duration_ms": 42.5, "request_size": 0, "response_size": 512, "trace_id": "abc123"}
  ]
}
```

## Coverage comparison

The **Real Traffic** page highlights:
- routes with real traffic but no active synthetic check, and
- active checks that have not seen real traffic.

New routes discovered only through SDK traffic are added to the catalog as `real_traffic` endpoints with active checks paused, so they never start synthetic requests automatically.
