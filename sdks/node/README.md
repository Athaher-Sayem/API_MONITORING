# @apimon/sdk

Non-blocking real-traffic monitoring for Express, NestJS, and Fastify. Zero runtime dependencies (Node.js 18+).

```bash
git clone https://github.com/Athaher-Sayem/API_MONITORING.git
npm install ./API_MONITORING/sdks/node
```

## Express

```js
const express = require("express");
const { apimonMiddleware } = require("@apimon/sdk");

const app = express();
const apimon = apimonMiddleware({
  apiKey: "apm_sdk_...",
  endpoint: "https://apimon.example.com",
  appName: "orders-api",
  framework: "express",
  ignorePaths: ["/health", "/metrics"],
  samplingRate: 1.0,
});
app.use(apimon);
```

## Fastify

```js
const { apimonFastifyPlugin } = require("@apimon/sdk");
fastify.register(apimonFastifyPlugin, { apiKey: "apm_sdk_...", endpoint: "https://apimon.example.com", appName: "orders-api", framework: "fastify" });
```

## NestJS

```ts
import { APP_INTERCEPTOR } from "@nestjs/core";
import { ApimonInterceptor } from "@apimon/sdk";

providers: [{ provide: APP_INTERCEPTOR, useClass: ApimonInterceptor }]
// or useValue: new ApimonInterceptor({ apiKey, endpoint, appName, framework: "nestjs" })
```

## Guarantees

- Route **patterns** only (`req.route.path` / Fastify route URL / Nest route); numeric and UUID path segments become `{id}` and query strings are stripped.
- Bounded in-memory queue, batched gzip POSTs, exponential backoff, unref'd timer, silent failure, never throws into request handling.
- Headers and bodies are not captured by default; if enabled they are redacted for authorization, cookies, passwords, tokens, API keys, cards, CVV, and SSN.
- Options: `samplingRate`, `ignorePaths`, `maxQueueSize` (1000), `batchSize` (100), `flushIntervalMs` (2000), `timeoutMs` (3000), `maxRetries` (2).
