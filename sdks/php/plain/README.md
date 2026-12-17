# APIMon Plain-PHP SDK (single file)

For PHP applications that do not use Laravel, APIMon ships a dependency-free single-file SDK: **`apimon.php`**.

- **Download:** `GET /api/v1/sdks/php/apimon.php` from your APIMon server (also linked in **Real Traffic → Install the SDK in your app → Plain PHP**).
- **Source:** [`apimon/sdk_assets/php/apimon.php`](../../../apimon/sdk_assets/php/apimon.php).

## Install

1. Copy `apimon.php` next to your PHP API entry point.
2. Add near the top of the entry point (e.g. `api/chat.php`):

```php
require __DIR__ . '/apimon.php';

apimon_install([
    'api_key' => 'apm_sdk_...',                       // from Real Traffic → Generate SDK key
    'endpoint' => 'http://127.0.0.1:8010/ingest/v1/batch', // reachable from this app server
    'app_name' => 'twostrangers-bd',
    'sampling_rate' => 1.0,
]);
```

For a whole site, upload `apimon.php` outside the web root and call `apimon_install()` from a shared bootstrap (or configure `auto_prepend_file` and call it once).

## What it captures

- Request method, normalized route pattern (query strings stripped, numeric/UUID segments become `{id}`), response status code, duration, timestamp, request size.
- No headers, bodies, cookies, or raw query strings are sent.
- Requires PHP 7.4+ with either cURL or URL-aware `file_get_contents` (standard on shared hosting/PHP-FPM).
- Buffers records in the system temp directory and flushes in batches when the response has finished (`fastcgi_finish_request` / `litespeed_finish_request` when available). Failed flushes are re-queued up to `max_queue` and silently retried on later requests.
- Options: `api_key`, `endpoint`, `app_name`, `sampling_rate`, `ignore_paths`, `batch_size` (20), `flush_interval` (5s), `timeout_ms` (1500), `queue_dir`, `max_queue` (500), `sdk_version`.

## Important: reachability

The `endpoint` URL must be reachable **from the PHP server running your app**. `127.0.0.1`/`localhost` only works when your PHP app runs on the same machine as APIMon. For a hosted site, expose APIMon at a public HTTPS URL, set `APIMON_BASE_URL` to that URL, restart APIMon, and copy the endpoint shown in the dashboard.
