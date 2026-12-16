<?php

return [
    // Project SDK API key from APIMon → Settings → API keys.
    'api_key' => env('APIMON_API_KEY', ''),

    // Base URL of your APIMon instance, or the full /ingest/v1/batch URL.
    'endpoint' => env('APIMON_ENDPOINT', 'http://127.0.0.1:8000'),

    'app_name' => env('APIMON_APP_NAME', env('APP_NAME', 'laravel-app')),
    'framework' => 'laravel',
    'sdk_version' => '1.0.0',

    // Fraction of requests to capture (0.0 – 1.0).
    'sampling_rate' => (float) env('APIMON_SAMPLING_RATE', 1.0),

    // Path prefixes that are never reported (e.g. health checks, Horizon, Telescope).
    'ignore_paths' => ['health', 'up', 'horizon', 'telescope', '_ignition'],

    // Headers and bodies are OFF by default. If enabled they are redacted first.
    'capture_headers' => false,
    'capture_body' => false,

    // Resource limits (all fail silently if exceeded or unreachable).
    'max_queue_size' => 1000,
    'batch_size' => 100,
    'timeout_s' => 3.0,
    'max_retries' => 2,
];
