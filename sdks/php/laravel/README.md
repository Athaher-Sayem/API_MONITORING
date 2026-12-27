# apimon/laravel

Non-blocking real-traffic monitoring middleware for Laravel (10, 11, 12 / PHP 8.1+).

```bash
git clone https://github.com/Athaher-Sayem/API_MONITORING.git
composer config repositories.apimon path ./API_MONITORING/sdks/php/laravel
composer require "apimon/laravel:*@dev"
php artisan vendor:publish --tag=apimon-config
```

Configure `.env`:

```dotenv
APIMON_API_KEY=apm_sdk_...
APIMON_ENDPOINT=https://apimon.example.com
APIMON_APP_NAME=orders-api
APIMON_SAMPLING_RATE=1.0
```

Register the middleware globally in `bootstrap/app.php` (Laravel 11/12):

```php
->withMiddleware(function (Middleware $middleware) {
    $middleware->append(\Apimon\Laravel\Middleware\ApimonMiddleware::class);
})
```

or in `app/Http/Kernel.php` (Laravel 10): `\Apimon\Laravel\Middleware\ApimonMiddleware::class`.

## Guarantees

- Captures the Laravel route **pattern** (`route()->uri()`), never query strings. Numeric/UUID segments are collapsed to `{id}`.
- Bounded in-memory queue, batched gzip POSTs after the response terminates, exponential backoff, silent failure; never blocks or crashes request handling.
- Headers and bodies are **off by default**. If enabled (`capture_headers`, `capture_body`), authorization, cookies, passwords, tokens, API keys, card numbers, CVV, and SSN are redacted before leaving the process.
- Options in `config/apimon.php`: `sampling_rate`, `ignore_paths`, `max_queue_size` (1000), `batch_size` (100), `timeout_s` (3), `max_retries` (2).
