"use strict";

const http = require("node:http");
const https = require("node:https");
const zlib = require("node:zlib");
const crypto = require("node:crypto");

const SDK_VERSION = "1.0.0";
const DEFAULT_ENDPOINT = "http://127.0.0.1:8000";
const NUMERIC = /^\d+$/;
const UUID_OR_HEX = /^(?:[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|[0-9a-fA-F]{12,}|[0-9a-fA-F]{8,})$/;
const ANGLE_PARAM = /<(?:int|string|uuid|path|float|slug|any):?([A-Za-z_][A-Za-z0-9_]*)>/g;
const SENSITIVE_PARTS = [
  "authorization", "cookie", "password", "passwd", "secret", "token", "api_key", "apikey", "api-key",
  "credit_card", "card_number", "cardnumber", "cvv", "cvc", "ssn", "session", "private_key",
];

function normalizeEndpoint(endpoint) {
  const value = String(endpoint || DEFAULT_ENDPOINT).trim().replace(/\/+$/, "");
  return value.includes("/ingest/v1/batch") ? value : `${value}/ingest/v1/batch`;
}

function normalizeRoutePattern(route) {
  if (!route) return "/";
  let path = String(route);
  if (/^https?:\/\//i.test(path)) {
    try { path = new URL(path).pathname; } catch { path = "/"; }
  }
  path = path.split("?")[0].split("#")[0].replace(ANGLE_PARAM, (_, name) => `{${name}}`);
  if (!path.startsWith("/")) path = `/${path}`;
  const segments = path.split("/").map((segment) => {
    if (!segment) return segment;
    if (segment.startsWith("{") && segment.endsWith("}")) return segment;
    if (segment.startsWith(":") && segment.length > 1) return `{${segment.slice(1)}}`;
    if (NUMERIC.test(segment) || UUID_OR_HEX.test(segment)) return "{id}";
    return segment;
  });
  const normalized = segments.join("/") || "/";
  return normalized.startsWith("/") ? normalized : `/${normalized}`;
}

function isSensitiveKey(key) {
  const lower = String(key).toLowerCase();
  return SENSITIVE_PARTS.some((part) => lower.includes(part));
}

function redactValue(value, depth = 0) {
  if (depth > 5) return "[TRUNCATED]";
  if (typeof value === "string") {
    return value.replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [REDACTED]").replace(/\b(?:\d[ -]*?){13,19}\b/g, "[REDACTED_CARD]").slice(0, 1000);
  }
  if (Array.isArray(value)) return value.slice(0, 50).map((item) => redactValue(item, depth + 1));
  if (value && typeof value === "object") return redactBody(value, depth + 1);
  return value;
}

function redactHeaders(headers) {
  const result = {};
  for (const [key, value] of Object.entries(headers || {})) {
    result[key] = isSensitiveKey(key) ? "[REDACTED]" : redactValue(String(value));
  }
  return result;
}

function redactBody(body, depth = 0) {
  if (typeof body === "string" || Buffer.isBuffer(body)) return redactValue(String(body), depth);
  if (Array.isArray(body)) return body.slice(0, 50).map((item) => redactValue(item, depth + 1));
  if (body && typeof body === "object") {
    const result = {};
    for (const [key, value] of Object.entries(body).slice(0, 100)) {
      result[key] = isSensitiveKey(key) ? "[REDACTED]" : redactValue(value, depth + 1);
    }
    return result;
  }
  return body;
}

function isoNow(value) {
  if (!value) return new Date().toISOString();
  if (value instanceof Date) return value.toISOString();
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? new Date().toISOString() : date.toISOString();
}

class APIMonClient {
  constructor(options = {}) {
    const apiKey = options.apiKey || options.api_key;
    if (!apiKey || !String(apiKey).trim()) throw new Error("APIMonClient requires an apiKey");
    this.apiKey = String(apiKey).trim();
    this.endpoint = normalizeEndpoint(options.endpoint);
    this.appName = options.appName || options.app_name || "node-app";
    this.language = options.language || "node";
    this.framework = options.framework || null;
    this.sdkVersion = SDK_VERSION;
    this.samplingRate = Math.max(0, Math.min(1, Number(options.samplingRate ?? options.sampling_rate ?? 1)));
    this.ignorePaths = Array.from(options.ignorePaths || options.ignore_paths || []).map((p) => String(p).replace(/\*+$/, "")).filter(Boolean);
    this.captureHeaders = Boolean(options.captureHeaders ?? options.capture_headers ?? false);
    this.captureBody = Boolean(options.captureBody ?? options.capture_body ?? false);
    this.maxQueueSize = Math.max(1, Number(options.maxQueueSize || options.max_queue_size || 1000));
    this.batchSize = Math.max(1, Number(options.batchSize || options.batch_size || 100));
    this.flushIntervalMs = Math.max(50, Number(options.flushIntervalMs || options.flush_interval_ms || 2000));
    this.timeoutMs = Math.max(100, Number(options.timeoutMs || options.timeout_ms || 3000));
    this.maxRetries = Math.max(0, Number(options.maxRetries ?? options.max_retries ?? 2));
    this.queue = [];
    this.droppedCount = 0;
    this.sentBatches = 0;
    this._closed = false;
    this._chain = Promise.resolve();
    this._timer = setInterval(() => { this._enqueueFlush(); }, this.flushIntervalMs);
    if (typeof this._timer.unref === "function") this._timer.unref();
    // Heartbeat so the dashboard lists this app before its first request.
    this._sendBatch([]).catch(() => {});
  }

  _shouldIgnore(path) {
    const clean = String(path).split("?")[0];
    return this.ignorePaths.some((prefix) => clean === prefix || clean.startsWith(`${prefix.replace(/\/+$/, "")}/`) || clean.startsWith(prefix));
  }

  record(input = {}) {
    try {
      const route = String(input.route || input.path || "/");
      if (this._closed || this._shouldIgnore(route)) return;
      if (this.samplingRate <= 0 || (this.samplingRate < 1 && Math.random() > this.samplingRate)) return;
      const entry = {
        timestamp: isoNow(input.timestamp),
        method: String(input.method || "GET").toUpperCase().slice(0, 10),
        route: normalizeRoutePattern(route),
        status_code: Number(input.statusCode ?? input.status_code ?? 200),
        duration_ms: Math.round(Math.max(0, Number(input.durationMs ?? input.duration_ms ?? 0)) * 1000) / 1000,
        request_size: Math.max(0, Number(input.requestSize ?? input.request_size ?? 0) || 0),
        response_size: Math.max(0, Number(input.responseSize ?? input.response_size ?? 0) || 0),
        error_class: input.errorClass || input.error_class ? String(input.errorClass || input.error_class).slice(0, 120) : null,
        error_message: input.errorMessage || input.error_message ? String(input.errorMessage || input.error_message).slice(0, 400) : null,
        trace_id: input.traceId || input.trace_id ? String(input.traceId || input.trace_id).slice(0, 80) : null,
      };
      if (this.captureHeaders && input.headers) entry.captured_headers = redactHeaders(input.headers);
      if (this.captureBody && input.body !== undefined) entry.captured_body = redactBody(input.body);
      if (this.queue.length >= this.maxQueueSize) {
        this.droppedCount += 1;
        return;
      }
      this.queue.push(entry);
    } catch {
      // Monitoring must never throw into the host application.
    }
  }

  _payload(records) {
    return Buffer.from(
      JSON.stringify({
        batch_id: crypto.randomUUID(),
        client: {
          app_name: this.appName,
          language: this.language,
          framework: this.framework,
          sdk_version: this.sdkVersion,
          sampling_rate: this.samplingRate,
        },
        records,
      }),
    );
  }

  _postOnce(body) {
    return new Promise((resolve) => {
      try {
        const target = new URL(this.endpoint);
        const transport = target.protocol === "https:" ? https : http;
        const request = transport.request(
          {
            protocol: target.protocol,
            hostname: target.hostname,
            port: target.port || (target.protocol === "https:" ? 443 : 80),
            path: `${target.pathname}${target.search}`,
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Content-Encoding": "gzip",
              "Content-Length": body.length,
              "X-API-Key": this.apiKey,
              "User-Agent": `apimon-sdk-node/${SDK_VERSION}`,
            },
            timeout: this.timeoutMs,
          },
          (response) => {
            response.resume();
            resolve(response.statusCode >= 200 && response.statusCode < 300);
          },
        );
        request.on("timeout", () => request.destroy(new Error("timeout")));
        request.on("error", () => resolve(false));
        request.end(body);
      } catch {
        resolve(false);
      }
    });
  }

  async _sendBatch(records) {
    try {
      const compressed = zlib.gzipSync(this._payload(records));
      for (let attempt = 0; attempt <= this.maxRetries; attempt += 1) {
        if (await this._postOnce(compressed)) {
          this.sentBatches += 1;
          return true;
        }
        if (attempt < this.maxRetries) await new Promise((resolve) => setTimeout(resolve, 250 * 2 ** attempt));
      }
    } catch {
      // silent failure
    }
    return false;
  }

  async _flushNow() {
    while (this.queue.length > 0) {
      const batch = this.queue.splice(0, this.batchSize);
      if (batch.length > 0) await this._sendBatch(batch);
    }
  }

  _enqueueFlush() {
    this._chain = this._chain.then(() => this._flushNow()).catch(() => {});
    return this._chain;
  }

  flush() {
    return this._enqueueFlush();
  }

  async close() {
    this._closed = true;
    clearInterval(this._timer);
    await this._enqueueFlush();
  }
}

function resolveClient(optionsOrClient) {
  return optionsOrClient instanceof APIMonClient ? optionsOrClient : new APIMonClient(optionsOrClient);
}

function elapsedMs(start) {
  return Number(process.hrtime.bigint() - start) / 1e6;
}

function requestSize(req) {
  const header = req.headers && (req.headers["content-length"] || req.headers["Content-Length"]);
  const size = Number(header || 0);
  return Number.isFinite(size) ? size : 0;
}

/** Express middleware. Records route patterns, never raw query strings. */
function apimonMiddleware(optionsOrClient) {
  const client = resolveClient(optionsOrClient);
  const middleware = function apimonExpressMiddleware(req, res, next) {
    const start = process.hrtime.bigint();
    let recorded = false;
    const finish = () => {
      if (recorded) return;
      recorded = true;
      const routePath = req.route && req.route.path ? `${req.baseUrl || ""}${req.route.path}` : req.path || req.url || "/";
      const length = Number(res.getHeader ? res.getHeader("content-length") : 0) || 0;
      client.record({
        method: req.method,
        route: routePath,
        statusCode: res.statusCode,
        durationMs: elapsedMs(start),
        requestSize: requestSize(req),
        responseSize: Number.isFinite(length) ? length : 0,
      });
    };
    res.on("finish", finish);
    res.on("close", finish);
    next();
  };
  middleware.client = client;
  return middleware;
}

/** Fastify plugin: fastify.register(apimonFastifyPlugin, { apiKey, endpoint, appName }) */
function apimonFastifyPlugin(fastify, options, done) {
  const client = resolveClient(options);
  const starts = new WeakMap();
  fastify.addHook("onRequest", (request, _reply, hookDone) => {
    starts.set(request, process.hrtime.bigint());
    hookDone();
  });
  fastify.addHook("onResponse", (request, reply, hookDone) => {
    const start = starts.get(request) || process.hrtime.bigint();
    const route = (request.routeOptions && request.routeOptions.url) || request.routerPath || request.url || "/";
    client.record({
      method: request.method,
      route,
      statusCode: reply.statusCode,
      durationMs: elapsedMs(start),
      requestSize: requestSize(request),
      responseSize: Number(reply.getHeader ? reply.getHeader("content-length") : 0) || 0,
    });
    hookDone();
  });
  fastify.addHook("onClose", (_instance, closeDone) => { client.close().finally(closeDone); });
  if (options && options.decorate !== false) fastify.decorate("apimon", client);
  done();
}

/** NestJS interceptor: providers: [{ provide: APP_INTERCEPTOR, useClass: ApimonInterceptor }] */
class ApimonInterceptor {
  constructor(optionsOrClient) {
    this.client = resolveClient(optionsOrClient);
  }
  intercept(context, next) {
    const request = context.switchToHttp().getRequest();
    const response = context.switchToHttp().getResponse();
    const start = process.hrtime.bigint();
    const route = request.route ? `${request.baseUrl || ""}${request.route.path}` : request.routeOptions?.url || request.path || request.url || "/";
    const record = (error) => this.client.record({
      method: request.method,
      route,
      statusCode: error ? 500 : response.statusCode,
      durationMs: elapsedMs(start),
      requestSize: requestSize(request),
      responseSize: Number(response.getHeader ? response.getHeader("content-length") : 0) || 0,
      errorClass: error ? error.name || "Error" : null,
      errorMessage: error ? String(error.message || "").slice(0, 400) : null,
    });
    let rxjs;
    try { rxjs = require("rxjs"); } catch { rxjs = null; }
    const stream = next.handle();
    if (rxjs && typeof rxjs.tap === "function") {
      return stream.pipe(rxjs.tap({ next: () => record(null), error: (error) => record(error) }));
    }
    return stream;
  }
}

module.exports = {
  APIMonClient,
  ApimonInterceptor,
  SDK_VERSION,
  apimonFastifyPlugin,
  apimonMiddleware,
  normalizeRoutePattern,
  redactBody,
  redactHeaders,
};
