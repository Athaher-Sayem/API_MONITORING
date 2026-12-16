<?php

namespace Apimon\Laravel\Middleware;

use Apimon\Laravel\ApimonClient;
use Closure;
use Illuminate\Http\Request;
use Throwable;

class ApimonMiddleware
{
    public function __construct(private readonly ApimonClient $client)
    {
    }

    public function handle(Request $request, Closure $next)
    {
        $started = hrtime(true);
        try {
            $response = $next($request);
        } catch (Throwable $exception) {
            $this->record($request, 500, $started, get_class($exception), $exception->getMessage());
            throw $exception;
        }
        $status = method_exists($response, 'getStatusCode') ? (int) $response->getStatusCode() : 200;
        $this->record($request, $status, $started, null, null, $response);
        return $response;
    }

    private function record(Request $request, int $status, int $started, ?string $errorClass, ?string $errorMessage, mixed $response = null): void
    {
        try {
            $route = $request->route();
            $pattern = null;
            if ($route !== null && method_exists($route, 'uri')) {
                $pattern = $route->uri();
            }
            $path = $pattern ?: $request->path();
            $requestSize = (int) ($request->headers->get('Content-Length') ?? 0);
            $responseSize = 0;
            if ($response !== null && method_exists($response, 'headers')) {
                $responseSize = (int) ($response->headers->get('Content-Length') ?? 0);
                if ($responseSize === 0 && method_exists($response, 'getContent')) {
                    $content = $response->getContent();
                    $responseSize = is_string($content) ? strlen($content) : 0;
                }
            }
            $this->client->record([
                'method' => $request->method(),
                'route' => '/' . ltrim((string) $path, '/'),
                'status_code' => $status,
                'duration_ms' => (hrtime(true) - $started) / 1_000_000,
                'request_size' => max(0, $requestSize),
                'response_size' => max(0, $responseSize),
                'error_class' => $errorClass,
                'error_message' => $errorMessage,
                'trace_id' => $request->headers->get('X-Request-Id'),
            ]);
        } catch (Throwable $e) {
            // Monitoring must never affect request handling.
        }
    }
}
