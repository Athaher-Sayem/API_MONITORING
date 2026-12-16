"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const zlib = require("node:zlib");
const { EventEmitter } = require("node:events");
const {
  APIMonClient,
  apimonMiddleware,
  apimonFastifyPlugin,
  normalizeRoutePattern,
  redactHeaders,
  redactBody,
} = require("../index.js");

function startCaptureServer() {
  const batches = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      const raw = Buffer.concat(chunks);
      const decoded = req.headers["content-encoding"] === "gzip" ? zlib.gunzipSync(raw) : raw;
      batches.push({ path: req.url, headers: req.headers, payload: JSON.parse(decoded.toString("utf8")) });
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end('{"accepted":0}');
    });
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({ url: `http://127.0.0.1:${port}`, server, batches });
    });
  });
}

function recordsFrom(batches) {
  return batches.flatMap((batch) => batch.payload.records);
}

test("normalizes route patterns and strips identifiers and query strings", () => {
  assert.equal(normalizeRoutePattern("/api/users/12345?expand=true"), "/api/users/{id}");
  assert.equal(normalizeRoutePattern("/api/users/550e8400-e29b-41d4-a716-446655440000"), "/api/users/{id}");
  assert.equal(normalizeRoutePattern("/api/orders/:orderId"), "/api/orders/{orderId}");
  assert.equal(normalizeRoutePattern("/api/books/<int:id>"), "/api/books/{id}");
  assert.equal(normalizeRoutePattern("https://api.example.com/orders/42"), "/orders/{id}");
  assert.equal(normalizeRoutePattern("/api/users/{id}"), "/api/users/{id}");
});

test("redacts sensitive headers and nested body fields", () => {
  const headers = redactHeaders({ Authorization: "Bearer abc", Cookie: "session=1", "X-Api-Key": "k", "X-Request-Id": "r1" });
  assert.equal(headers.Authorization, "[REDACTED]");
  assert.equal(headers.Cookie, "[REDACTED]");
  assert.equal(headers["X-Api-Key"], "[REDACTED]");
  assert.equal(headers["X-Request-Id"], "r1");
  const body = redactBody({ email: "a@b.com", password: "p", nested: { access_token: "t", card_number: "4111111111111111", cvv: "123" }, note: "Bearer secretvalue 4111111111111111" });
  assert.equal(body.password, "[REDACTED]");
  assert.equal(body.nested.access_token, "[REDACTED]");
  assert.equal(body.nested.card_number, "[REDACTED]");
  assert.equal(body.nested.cvv, "[REDACTED]");
  assert.ok(!body.note.includes("secretvalue"));
  assert.ok(!body.note.includes("4111111111111111"));
  assert.equal(body.email, "a@b.com");
});

test("client batches gzip requests with heartbeat and client info", async () => {
  const capture = await startCaptureServer();
  const client = new APIMonClient({
    apiKey: "apm_node_key",
    endpoint: capture.url,
    appName: "node-orders-api",
    framework: "express",
    flushIntervalMs: 60000,
    timeoutMs: 1000,
    maxRetries: 0,
  });
  client.record({ method: "get", route: "/orders/123", statusCode: 200, durationMs: 12.5, responseSize: 50, traceId: "t1" });
  client.record({ method: "POST", route: "/orders", statusCode: 500, durationMs: 30, errorClass: "Error", errorMessage: "boom" });
  await client.flush();
  await client.close();
  capture.server.close();

  assert.ok(capture.batches.length >= 2, "expected heartbeat plus data batch");
  assert.equal(capture.batches[0].path, "/ingest/v1/batch");
  assert.equal(capture.batches[0].headers["x-api-key"], "apm_node_key");
  assert.equal(capture.batches[0].headers["content-encoding"], "gzip");
  assert.equal(capture.batches[0].payload.client.app_name, "node-orders-api");
  assert.equal(capture.batches[0].payload.client.language, "node");
  assert.equal(capture.batches[0].payload.client.framework, "express");
  assert.deepEqual(capture.batches[0].payload.records, []);
  const records = recordsFrom(capture.batches);
  assert.equal(records.length, 2);
  assert.equal(records[0].route, "/orders/{id}");
  assert.equal(records[0].method, "GET");
  assert.equal(records[0].status_code, 200);
  assert.equal(records[0].duration_ms, 12.5);
  assert.equal(records[0].trace_id, "t1");
  assert.equal(records[1].route, "/orders");
  assert.equal(records[1].status_code, 500);
  assert.equal(records[1].error_class, "Error");
  assert.ok(!("captured_headers" in records[0]));
  assert.ok(!("captured_body" in records[0]));
});

test("express middleware captures finished requests using route patterns", async () => {
  const capture = await startCaptureServer();
  const middleware = apimonMiddleware({
    apiKey: "apm_express",
    endpoint: capture.url,
    appName: "express-api",
    framework: "express",
    flushIntervalMs: 60000,
    timeoutMs: 1000,
    maxRetries: 0,
  });
  const req = { method: "GET", route: { path: "/users/:id" }, baseUrl: "/api", headers: { "content-length": "0" } };
  const res = new EventEmitter();
  res.statusCode = 200;
  res.getHeader = (name) => (name === "content-length" ? "25" : undefined);
  let nextCalled = false;
  middleware(req, res, () => { nextCalled = true; });
  assert.equal(nextCalled, true);
  res.emit("finish");
  await middleware.client.flush();
  await middleware.client.close();
  capture.server.close();
  const records = recordsFrom(capture.batches);
  assert.equal(records.length, 1);
  assert.equal(records[0].route, "/api/users/{id}");
  assert.equal(records[0].status_code, 200);
  assert.equal(records[0].response_size, 25);
});

test("fastify plugin registers hooks and records route patterns", async () => {
  const capture = await startCaptureServer();
  const hooks = {};
  const decorated = {};
  const fakeFastify = {
    addHook(name, fn) { hooks[name] = fn; },
    decorate(name, value) { decorated[name] = value; },
  };
  let doneCalled = false;
  apimonFastifyPlugin(
    fakeFastify,
    { apiKey: "apm_fastify", endpoint: capture.url, appName: "fastify-api", framework: "fastify", flushIntervalMs: 60000, timeoutMs: 1000, maxRetries: 0 },
    () => { doneCalled = true; },
  );
  assert.equal(doneCalled, true);
  assert.ok(decorated.apimon);
  const request = { method: "POST", routeOptions: { url: "/orders/:orderId" }, headers: { "content-length": "10" } };
  const reply = { statusCode: 201, getHeader: () => "42" };
  let hookDone = false;
  hooks.onRequest(request, reply, () => { hookDone = true; });
  assert.equal(hookDone, true);
  hooks.onResponse(request, reply, () => {});
  await decorated.apimon.flush();
  await decorated.apimon.close();
  capture.server.close();
  const records = recordsFrom(capture.batches);
  assert.equal(records.length, 1);
  assert.equal(records[0].route, "/orders/{orderId}");
  assert.equal(records[0].status_code, 201);
  assert.equal(records[0].request_size, 10);
  assert.equal(records[0].response_size, 42);
});

test("queue is bounded, sampling zero drops records, and offline delivery never throws", async () => {
  const offline = new APIMonClient({ apiKey: "apm_offline", endpoint: "http://127.0.0.1:1", maxQueueSize: 2, flushIntervalMs: 60000, timeoutMs: 150, maxRetries: 0 });
  for (let i = 0; i < 10; i += 1) offline.record({ route: `/items/${i}`, statusCode: 200, durationMs: 2 });
  assert.ok(offline.droppedCount >= 8);
  await offline.flush();
  await offline.close();

  const sampling = new APIMonClient({ apiKey: "apm_zero", endpoint: "http://127.0.0.1:1", samplingRate: 0, flushIntervalMs: 60000, timeoutMs: 150, maxRetries: 0 });
  sampling.record({ route: "/anything", statusCode: 200, durationMs: 1 });
  assert.equal(sampling.queue.length, 0);
  await sampling.close();

  const ignore = new APIMonClient({ apiKey: "apm_ignore", endpoint: "http://127.0.0.1:1", ignorePaths: ["/health", "/internal/*"], flushIntervalMs: 60000, timeoutMs: 150, maxRetries: 0 });
  ignore.record({ route: "/health", statusCode: 200, durationMs: 1 });
  ignore.record({ route: "/internal/metrics", statusCode: 200, durationMs: 1 });
  ignore.record({ route: "/real/request", statusCode: 200, durationMs: 1 });
  assert.equal(ignore.queue.length, 1);
  await ignore.close();
});

test("captureHeaders and captureBody are redacted when explicitly enabled", async () => {
  const capture = await startCaptureServer();
  const client = new APIMonClient({ apiKey: "apm_capture", endpoint: capture.url, captureHeaders: true, captureBody: true, flushIntervalMs: 60000, timeoutMs: 1000, maxRetries: 0 });
  client.record({ route: "/login", method: "POST", statusCode: 200, durationMs: 5, headers: { Authorization: "Bearer hidden", "X-Trace": "ok" }, body: { password: "secret", email: "a@b.com" } });
  await client.flush();
  await client.close();
  capture.server.close();
  const record = recordsFrom(capture.batches).slice(-1)[0];
  assert.equal(record.captured_headers.Authorization, "[REDACTED]");
  assert.equal(record.captured_headers["X-Trace"], "ok");
  assert.equal(record.captured_body.password, "[REDACTED]");
  assert.equal(record.captured_body.email, "a@b.com");
});

test("constructor rejects missing API key", () => {
  assert.throws(() => new APIMonClient({}), /apiKey/);
});
