<?php
/**
 * APIMon plain-PHP real-traffic SDK (single file, no dependencies, PHP 7.4+).
 *
 * Copy this file next to your PHP entry point and add near the top:
 *
 *   require __DIR__ . '/apimon.php';
 *   apimon_install([
 *       'api_key' => 'apm_sdk_...',
 *       'endpoint' => 'http://127.0.0.1:8010/ingest/v1/batch',
 *       'app_name' => 'my-php-app',
 *       'sampling_rate' => 1.0,
 *   ]);
 *
 * For a whole site, set auto_prepend_file=/path/to/apimon.php and call apimon_install()
 * from a bootstrap file, or include it from each API script. The SDK records request
 * metadata only (method, route pattern, status, duration, sizes); query strings, headers
 * and bodies are never collected. Delivery is best-effort, buffered in a temp queue, and
 * never throws into your application.
 */

if (!function_exists('apimon_install')) {
    /**
     * Install the shutdown tracker for the current request.
     *
     * Supported options:
     *  - api_key (required)       project SDK key (apm_sdk_...)
     *  - endpoint (required)      ingest URL, e.g. https://apimon.example.com/ingest/v1/batch
     *  - app_name                 display name in APIMon (default: php-app)
     *  - sampling_rate            0..1, default 1.0
     *  - ignore_paths             list of path prefixes to skip
     *  - batch_size               records queued before an early flush (default 20)
     *  - flush_interval           seconds between flushes (default 5)
     *  - timeout_ms               HTTP timeout per flush (default 1500)
     *  - queue_dir                writable temp directory (default system temp/apimon-sdk)
     *  - max_queue                hard cap on queued records (default 500)
     *  - sdk_version              reported SDK version
     */
    function apimon_install(array $config): bool
    {
        static $installed = false;
        $apiKey = isset($config['api_key']) ? trim((string) $config['api_key']) : '';
        $endpoint = isset($config['endpoint']) ? trim((string) $config['endpoint']) : '';
        if ($installed || $apiKey === '' || $endpoint === '') {
            return false;
        }
        $installed = true;
        $baseDir = function_exists('sys_get_temp_dir') ? sys_get_temp_dir() : '/tmp';
        $options = [
            'api_key' => $apiKey,
            'endpoint' => $endpoint,
            'app_name' => isset($config['app_name']) && $config['app_name'] !== '' ? (string) $config['app_name'] : 'php-app',
            'framework' => isset($config['framework']) && $config['framework'] !== '' ? (string) $config['framework'] : 'plain',
            'sdk_version' => isset($config['sdk_version']) && $config['sdk_version'] !== '' ? (string) $config['sdk_version'] : '1.0.0',
            'sampling_rate' => isset($config['sampling_rate']) ? max(0.0, min(1.0, (float) $config['sampling_rate'])) : 1.0,
            'ignore_paths' => isset($config['ignore_paths']) && is_array($config['ignore_paths']) ? $config['ignore_paths'] : [],
            'batch_size' => isset($config['batch_size']) ? max(1, min(500, (int) $config['batch_size'])) : 20,
            'flush_interval' => isset($config['flush_interval']) ? max(0, (int) $config['flush_interval']) : 5,
            'timeout_ms' => isset($config['timeout_ms']) ? max(100, min(10000, (int) $config['timeout_ms'])) : 1500,
            'queue_dir' => isset($config['queue_dir']) && $config['queue_dir'] !== '' ? (string) $config['queue_dir'] : rtrim($baseDir, "/\\") . DIRECTORY_SEPARATOR . 'apimon-sdk',
            'max_queue' => isset($config['max_queue']) ? max(10, (int) $config['max_queue']) : 500,
        ];
        register_shutdown_function(function () use ($options) {
            apimon_sdk_capture_and_flush($options);
        });
        return true;
    }

    function apimon_sdk_capture_and_flush(array $options): void
    {
        try {
            $sampling = (float) $options['sampling_rate'];
            if ($sampling <= 0.0) {
                return;
            }
            if ($sampling < 1.0 && (mt_rand() / max(1, mt_getrandmax())) > $sampling) {
                return;
            }
            $method = strtoupper(isset($_SERVER['REQUEST_METHOD']) ? (string) $_SERVER['REQUEST_METHOD'] : 'GET');
            if (!in_array($method, ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'], true)) {
                return;
            }
            $uri = isset($_SERVER['REQUEST_URI']) ? (string) $_SERVER['REQUEST_URI'] : '/';
            $path = parse_url($uri, PHP_URL_PATH);
            if (!is_string($path) || $path === '') {
                $path = '/';
            }
            foreach ($options['ignore_paths'] as $prefix) {
                if (is_string($prefix) && $prefix !== '' && strpos($path, $prefix) === 0) {
                    return;
                }
            }
            $status = function_exists('http_response_code') ? (int) http_response_code() : 200;
            if ($status < 100 || $status > 599) {
                $status = 200;
            }
            $started = isset($_SERVER['REQUEST_TIME_FLOAT']) ? (float) $_SERVER['REQUEST_TIME_FLOAT'] : microtime(true);
            $durationMs = max(0.0, (microtime(true) - $started) * 1000.0);
            $requestSize = 0;
            if (isset($_SERVER['CONTENT_LENGTH']) && is_numeric($_SERVER['CONTENT_LENGTH'])) {
                $requestSize = max(0, (int) $_SERVER['CONTENT_LENGTH']);
            }
            $record = [
                'timestamp' => gmdate('Y-m-d\TH:i:s\Z'),
                'method' => $method,
                'route' => apimon_sdk_normalize_route($path),
                'status_code' => $status,
                'duration_ms' => round($durationMs, 3),
                'request_size' => min($requestSize, 1000000000),
                'response_size' => 0,
            ];
            // Flush the client response first on PHP-FPM / LiteSpeed when available so
            // batching and HTTP delivery never add latency to the user's request.
            if (function_exists('fastcgi_finish_request')) {
                @fastcgi_finish_request();
            } elseif (function_exists('litespeed_finish_request')) {
                @litespeed_finish_request();
            }
            apimon_sdk_enqueue_and_maybe_flush($options, $record);
        } catch (Throwable $error) {
            // Real-traffic collection must never affect the host application.
        }
    }

    function apimon_sdk_normalize_route(string $path): string
    {
        $path = '/' . ltrim($path, '/');
        $segments = explode('/', $path);
        foreach ($segments as $index => $segment) {
            if ($segment === '') {
                continue;
            }
            $isNumeric = preg_match('/^\d+$/', $segment) === 1;
            $isUuid = preg_match('/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i', $segment) === 1;
            $isLongHex = preg_match('/^[0-9a-f]{12,}$/i', $segment) === 1;
            $isPrefixedId = strlen($segment) >= 10 && preg_match('/^[0-9a-f_-]+$/i', $segment) === 1 && preg_match('/\d/', $segment) === 1;
            if ($isNumeric || $isUuid || $isLongHex || $isPrefixedId) {
                $segments[$index] = '{id}';
            }
        }
        $route = implode('/', $segments);
        if ($route === '') {
            $route = '/';
        }
        if ($route !== '/') {
            $route = rtrim($route, '/');
        }
        return substr($route, 0, 500);
    }

    function apimon_sdk_queue_paths(array $options): array
    {
        $dir = rtrim($options['queue_dir'], "/\\");
        if (!is_dir($dir)) {
            @mkdir($dir, 0700, true);
        }
        $hash = substr(hash('sha256', $options['api_key'] . '|' . $options['app_name']), 0, 16);
        return [
            $dir . DIRECTORY_SEPARATOR . 'queue-' . $hash . '.jsonl',
            $dir . DIRECTORY_SEPARATOR . 'last-' . $hash,
        ];
    }

    function apimon_sdk_enqueue_and_maybe_flush(array $options, array $record): void
    {
        $encoded = json_encode($record, JSON_UNESCAPED_SLASHES);
        if (!is_string($encoded)) {
            return;
        }
        list($queuePath, $lastPath) = apimon_sdk_queue_paths($options);
        $handle = @fopen($queuePath, 'c+');
        if (!$handle) {
            return;
        }
        $batchLines = [];
        $shouldFlush = false;
        if (@flock($handle, LOCK_EX)) {
            @fseek($handle, 0, SEEK_END);
            @fwrite($handle, $encoded . "\n");
            @fflush($handle);
            $contents = @stream_get_contents($handle, -1, 0);
            if ($contents === false) {
                $contents = '';
            }
            $lines = array_values(array_filter(explode("\n", $contents), function ($line) {
                return trim($line) !== '';
            }));
            if (count($lines) > $options['max_queue']) {
                $lines = array_slice($lines, -1 * $options['max_queue']);
            }
            $lastFlush = @filemtime($lastPath);
            $elapsed = time() - (is_int($lastFlush) ? $lastFlush : 0);
            $shouldFlush = count($lines) >= $options['batch_size'] || $elapsed >= $options['flush_interval'];
            if ($shouldFlush) {
                $batchLines = array_slice($lines, 0, min(500, count($lines)));
                $remaining = array_slice($lines, count($batchLines));
                @ftruncate($handle, 0);
                @rewind($handle);
                if (count($remaining) > 0) {
                    @fwrite($handle, implode("\n", $remaining) . "\n");
                }
                @fflush($handle);
                @touch($lastPath);
            } else {
                @ftruncate($handle, 0);
                @rewind($handle);
                if (count($lines) > 0) {
                    @fwrite($handle, implode("\n", $lines) . "\n");
                }
                @fflush($handle);
            }
            @flock($handle, LOCK_UN);
        }
        @fclose($handle);
        if (!$shouldFlush || count($batchLines) === 0) {
            return;
        }
        $sent = apimon_sdk_send_batch($options, $batchLines);
        if (!$sent) {
            apimon_sdk_requeue($queuePath, $batchLines, $options['max_queue']);
        }
    }

    function apimon_sdk_send_batch(array $options, array $batchLines): bool
    {
        $records = [];
        foreach ($batchLines as $line) {
            $decoded = json_decode($line, true);
            if (is_array($decoded)) {
                $records[] = $decoded;
            }
        }
        if (count($records) === 0) {
            return true;
        }
        $batchId = function_exists('random_bytes') ? bin2hex(random_bytes(16)) : md5(uniqid('', true) . mt_rand());
        $payload = [
            'batch_id' => $batchId,
            'client' => [
                'app_name' => $options['app_name'],
                'language' => 'php',
                'framework' => $options['framework'],
                'sdk_version' => $options['sdk_version'],
                'sampling_rate' => (float) $options['sampling_rate'],
            ],
            'records' => $records,
        ];
        $json = json_encode($payload, JSON_UNESCAPED_SLASHES);
        if (!is_string($json)) {
            return false;
        }
        $body = $json;
        $headers = [
            'Content-Type: application/json',
            'X-API-Key: ' . $options['api_key'],
        ];
        if (function_exists('gzencode')) {
            $compressed = @gzencode($json, 1);
            if (is_string($compressed) && $compressed !== '') {
                $body = $compressed;
                $headers[] = 'Content-Encoding: gzip';
            }
        }
        if (function_exists('curl_init')) {
            $curl = @curl_init($options['endpoint']);
            if ($curl) {
                @curl_setopt_array($curl, [
                    CURLOPT_POST => true,
                    CURLOPT_POSTFIELDS => $body,
                    CURLOPT_HTTPHEADER => $headers,
                    CURLOPT_RETURNTRANSFER => true,
                    CURLOPT_TIMEOUT_MS => (int) $options['timeout_ms'],
                    CURLOPT_CONNECTTIMEOUT_MS => min(1000, (int) $options['timeout_ms']),
                    CURLOPT_NOSIGNAL => true,
                    CURLOPT_SSL_VERIFYPEER => true,
                ]);
                $result = @curl_exec($curl);
                $status = (int) @curl_getinfo($curl, CURLINFO_HTTP_CODE);
                @curl_close($curl);
                return is_string($result) && $status >= 200 && $status < 300;
            }
        }
        $context = @stream_context_create([
            'http' => [
                'method' => 'POST',
                'header' => implode("\r\n", $headers),
                'content' => $body,
                'timeout' => max(0.2, ((int) $options['timeout_ms']) / 1000.0),
                'ignore_errors' => true,
            ],
        ]);
        $result = @file_get_contents($options['endpoint'], false, $context);
        return $result !== false;
    }

    function apimon_sdk_requeue(string $queuePath, array $failedLines, int $maxQueue): void
    {
        $handle = @fopen($queuePath, 'c+');
        if (!$handle) {
            return;
        }
        if (@flock($handle, LOCK_EX)) {
            @fseek($handle, 0, SEEK_END);
            foreach ($failedLines as $line) {
                @fwrite($handle, $line . "\n");
            }
            @fflush($handle);
            $contents = @stream_get_contents($handle, -1, 0);
            $lines = $contents === false || $contents === '' ? [] : array_values(array_filter(explode("\n", $contents), function ($line) {
                return trim($line) !== '';
            }));
            if (count($lines) > $maxQueue) {
                $lines = array_slice($lines, -1 * $maxQueue);
                @ftruncate($handle, 0);
                @rewind($handle);
                @fwrite($handle, implode("\n", $lines) . "\n");
                @fflush($handle);
            }
            @flock($handle, LOCK_UN);
        }
        @fclose($handle);
    }
}
