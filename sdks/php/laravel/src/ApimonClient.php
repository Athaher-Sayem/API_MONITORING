<?php

namespace Apimon\Laravel;

use Throwable;

/**
 * Bounded in-memory queue with batched gzip delivery.
 * Every public method swallows exceptions: monitoring never breaks the host app.
 */
class ApimonClient
{
    private array $config;
    private array $queue = [];
    public int $dropped = 0;
    private bool $heartbeatSent = false;

    public function __construct(array $config)
    {
        $this->config = array_merge([
            'api_key' => '',
            'endpoint' => 'http://127.0.0.1:8000',
            'app_name' => 'laravel-app',
            'framework' => 'laravel',
            'sdk_version' => '1.0.0',
            'sampling_rate' => 1.0,
            'ignore_paths' => [],
            'capture_headers' => false,
            'capture_body' => false,
            'max_queue_size' => 1000,
            'batch_size' => 100,
            'timeout_s' => 3.0,
            'max_retries' => 2,
        ], $config);
        $this->config['endpoint'] = $this->normalizeEndpoint((string) $this->config['endpoint']);
        $this->config['api_key'] = trim((string) $this->config['api_key']);
    }

    private function normalizeEndpoint(string $endpoint): string
    {
        $value = rtrim(trim($endpoint), '/');
        if ($value === '') {
            $value = 'http://127.0.0.1:8000';
        }
        return str_contains($value, '/ingest/v1/batch') ? $value : $value . '/ingest/v1/batch';
    }

    public static function normalizeRoutePattern(string $route): string
    {
        $path = parse_url($route, PHP_URL_PATH) ?: $route;
        $path = preg_split('/[?#]/', (string) $path)[0] ?? '/';
        $path = preg_replace('/<(?:(?:int|string|uuid|path|float|slug|any):)?([A-Za-z_][A-Za-z0-9_]*)>/', '{$1}', (string) $path) ?? '/';
        if ($path === '' || $path[0] !== '/') {
            $path = '/' . $path;
        }
        $segments = explode('/', $path);
        foreach ($segments as $index => $segment) {
            if ($segment === '') {
                continue;
            }
            if (preg_match('/^\{.+\}$/', $segment)) {
                continue;
            }
            if (str_starts_with($segment, ':') && strlen($segment) > 1) {
                $segments[$index] = '{' . substr($segment, 1) . '}';
                continue;
            }
            if (preg_match('/^\d+$/', $segment) || preg_match('/^(?:[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|[0-9a-fA-F]{8,})$/', $segment)) {
                $segments[$index] = '{id}';
            }
        }
        $normalized = implode('/', $segments);
        return str_starts_with($normalized, '/') ? $normalized : '/' . $normalized;
    }

    private function shouldIgnore(string $route): bool
    {
        $clean = ltrim((string) parse_url($route, PHP_URL_PATH), '/');
        foreach ((array) $this->config['ignore_paths'] as $prefix) {
            $prefix = trim((string) $prefix, '/');
            if ($prefix !== '' && ($clean === $prefix || str_starts_with($clean, $prefix . '/'))) {
                return true;
            }
        }
        return false;
    }

    public function record(array $input): void
    {
        try {
            if ($this->config['api_key'] === '') {
                return;
            }
            $route = (string) ($input['route'] ?? $input['path'] ?? '/');
            if ($this->shouldIgnore($route)) {
                return;
            }
            $rate = (float) $this->config['sampling_rate'];
            if ($rate <= 0.0 || ($rate < 1.0 && random_int(0, 1000000) / 1000000 > $rate)) {
                return;
            }
            $entry = [
                'timestamp' => gmdate('c'),
                'method' => strtoupper(substr((string) ($input['method'] ?? 'GET'), 0, 10)),
                'route' => self::normalizeRoutePattern($route),
                'status_code' => (int) ($input['status_code'] ?? 200),
                'duration_ms' => round(max(0.0, (float) ($input['duration_ms'] ?? 0.0)), 3),
                'request_size' => max(0, (int) ($input['request_size'] ?? 0)),
                'response_size' => max(0, (int) ($input['response_size'] ?? 0)),
                'error_class' => isset($input['error_class']) ? substr((string) $input['error_class'], 0, 120) : null,
                'error_message' => isset($input['error_message']) ? substr((string) $input['error_message'], 0, 400) : null,
                'trace_id' => isset($input['trace_id']) ? substr((string) $input['trace_id'], 0, 80) : null,
            ];
            if ($this->config['capture_headers'] && !empty($input['headers'])) {
                $entry['captured_headers'] = $this->redactHeaders((array) $input['headers']);
            }
            if ($this->config['capture_body'] && array_key_exists('body', $input)) {
                $entry['captured_body'] = $this->redactBody($input['body']);
            }
            if (count($this->queue) >= (int) $this->config['max_queue_size']) {
                $this->dropped++;
                return;
            }
            $this->queue[] = $entry;
            if (count($this->queue) >= (int) $this->config['batch_size']) {
                $this->flush();
            }
        } catch (Throwable $e) {
            // Silent by design.
        }
    }

    public function sendHeartbeat(): void
    {
        if ($this->heartbeatSent || $this->config['api_key'] === '') {
            return;
        }
        $this->heartbeatSent = true;
        $this->sendBatch([]);
    }

    public function flush(): void
    {
        try {
            while (!empty($this->queue)) {
                $batch = array_splice($this->queue, 0, max(1, (int) $this->config['batch_size']));
                if (!empty($batch)) {
                    $this->sendBatch($batch);
                }
            }
        } catch (Throwable $e) {
            // Silent by design.
        }
    }

    private function clientInfo(): array
    {
        return [
            'app_name' => (string) $this->config['app_name'],
            'language' => 'php',
            'framework' => $this->config['framework'] ?: 'laravel',
            'sdk_version' => (string) $this->config['sdk_version'],
            'sampling_rate' => (float) $this->config['sampling_rate'],
        ];
    }

    private function payload(array $records): array
    {
        return [
            'batch_id' => bin2hex(random_bytes(16)),
            'client' => $this->clientInfo(),
            'records' => array_values($records),
        ];
    }

    private function sendBatch(array $records): bool
    {
        try {
            $json = json_encode($this->payload($records), JSON_UNESCAPED_SLASHES);
            if ($json === false) {
                return false;
            }
            $body = gzencode($json, 6);
            if ($body === false) {
                return false;
            }
            $client = new \GuzzleHttp\Client([
                'http_errors' => false,
                'timeout' => (float) $this->config['timeout_s'],
                'connect_timeout' => min(2.0, (float) $this->config['timeout_s']),
            ]);
            $attempts = max(0, (int) $this->config['max_retries']) + 1;
            for ($attempt = 0; $attempt < $attempts; $attempt++) {
                try {
                    $response = $client->post($this->config['endpoint'], [
                        'body' => $body,
                        'headers' => [
                            'Content-Type' => 'application/json',
                            'Content-Encoding' => 'gzip',
                            'X-API-Key' => (string) $this->config['api_key'],
                            'User-Agent' => 'apimon-sdk-php/' . $this->config['sdk_version'],
                        ],
                    ]);
                    $status = $response->getStatusCode();
                    if ($status >= 200 && $status < 300) {
                        return true;
                    }
                } catch (Throwable $e) {
                    // retry below
                }
                if ($attempt < $attempts - 1) {
                    usleep((int) (250000 * (2 ** $attempt)));
                }
            }
        } catch (Throwable $e) {
            return false;
        }
        return false;
    }

    private function isSensitiveKey(string $key): bool
    {
        $lower = strtolower($key);
        foreach (['authorization', 'cookie', 'password', 'passwd', 'secret', 'token', 'api_key', 'apikey', 'api-key', 'credit_card', 'card_number', 'cardnumber', 'cvv', 'cvc', 'ssn', 'session', 'private_key'] as $part) {
            if (str_contains($lower, $part)) {
                return true;
            }
        }
        return false;
    }

    private function redactValue(mixed $value, int $depth = 0): mixed
    {
        if ($depth > 5) {
            return '[TRUNCATED]';
        }
        if (is_string($value)) {
            $value = preg_replace('/Bearer\s+[A-Za-z0-9._~+\/=-]+/i', 'Bearer [REDACTED]', $value) ?? $value;
            $value = preg_replace('/\b(?:\d[ -]*?){13,19}\b/', '[REDACTED_CARD]', $value) ?? $value;
            return substr($value, 0, 1000);
        }
        if (is_array($value)) {
            $result = [];
            foreach (array_slice($value, 0, 100, true) as $key => $item) {
                $result[$key] = is_string($key) && $this->isSensitiveKey($key) ? '[REDACTED]' : $this->redactValue($item, $depth + 1);
            }
            return $result;
        }
        return $value;
    }

    private function redactHeaders(array $headers): array
    {
        $result = [];
        foreach ($headers as $key => $value) {
            $values = is_array($value) ? implode(', ', $value) : (string) $value;
            $result[(string) $key] = $this->isSensitiveKey((string) $key) ? '[REDACTED]' : $this->redactValue($values);
        }
        return $result;
    }

    private function redactBody(mixed $body): mixed
    {
        return $this->redactValue($body);
    }
}
