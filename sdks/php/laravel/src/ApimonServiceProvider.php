<?php

namespace Apimon\Laravel;

use Apimon\Laravel\Middleware\ApimonMiddleware;
use Illuminate\Support\ServiceProvider;

class ApimonServiceProvider extends ServiceProvider
{
    public function register(): void
    {
        $this->mergeConfigFrom(__DIR__ . '/../config/apimon.php', 'apimon');

        $this->app->singleton(ApimonClient::class, function ($app) {
            $config = (array) $app['config']->get('apimon', []);
            $client = new ApimonClient($config);
            // Heartbeat so APIMon lists the app before its first request arrives.
            $client->sendHeartbeat();
            return $client;
        });
    }

    public function boot(): void
    {
        $this->publishes([
            __DIR__ . '/../config/apimon.php' => config_path('apimon.php'),
        ], 'apimon-config');

        $router = $this->app['router'];
        if (method_exists($router, 'aliasMiddleware')) {
            $router->aliasMiddleware('apimon', ApimonMiddleware::class);
        }

        // Flush queued batches after the response has been sent to the client.
        $this->app->terminating(function () {
            try {
                if ($this->app->bound(ApimonClient::class)) {
                    $this->app->make(ApimonClient::class)->flush();
                }
            } catch (\Throwable $e) {
                // Silent by design.
            }
        });
    }
}
