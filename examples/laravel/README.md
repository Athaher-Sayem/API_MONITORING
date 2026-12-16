# Laravel sample app

A minimal Laravel API that reports real traffic to APIMon using `apimon/laravel`.

1. Create a Laravel project and install the local SDK package:
   ```bash
   composer create-project laravel/laravel sample-orders-api
   cd sample-orders-api
   composer config repositories.apimon path ../../sdks/php/laravel
   composer require apimon/laravel:*
   php artisan vendor:publish --tag=apimon-config
   ```
2. Set in `.env`:
   ```dotenv
   APIMON_API_KEY=apm_sdk_...
   APIMON_ENDPOINT=http://127.0.0.1:8000
   APIMON_APP_NAME=sample-laravel-api
   ```
3. Register the middleware globally in `bootstrap/app.php`:
   ```php
   ->withMiddleware(function (Middleware $middleware) {
       $middleware->append(\Apimon\Laravel\Middleware\ApimonMiddleware::class);
   })
   ```
4. Add routes in `routes/api.php`:
   ```php
   Route::get('/orders', fn () => response()->json(['items' => [['id' => 1, 'status' => 'paid']]]));
   Route::get('/orders/{id}', fn (int $id) => response()->json(['id' => $id, 'status' => 'paid']));
   Route::post('/orders', fn () => response()->json(['id' => 2, 'status' => 'pending'], 201));
   ```
5. Serve and generate traffic:
   ```bash
   php artisan serve --port=9000
   curl http://127.0.0.1:9000/api/orders
   curl http://127.0.0.1:9000/api/orders/42
   ```

The route `/api/orders/42` is reported as the pattern `/api/orders/{id}` and appears in **Real Traffic** within a few seconds.
