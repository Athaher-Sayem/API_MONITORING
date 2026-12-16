export interface APIMonClientOptions {
  apiKey: string;
  endpoint?: string;
  appName?: string;
  language?: string;
  framework?: string;
  samplingRate?: number;
  ignorePaths?: string[];
  captureHeaders?: boolean;
  captureBody?: boolean;
  maxQueueSize?: number;
  batchSize?: number;
  flushIntervalMs?: number;
  timeoutMs?: number;
  maxRetries?: number;
}

export interface RecordInput {
  method?: string;
  route: string;
  statusCode?: number;
  durationMs?: number;
  requestSize?: number;
  responseSize?: number;
  errorClass?: string | null;
  errorMessage?: string | null;
  traceId?: string | null;
  timestamp?: string | Date;
  headers?: Record<string, string>;
  body?: unknown;
}

export class APIMonClient {
  constructor(options: APIMonClientOptions);
  droppedCount: number;
  sentBatches: number;
  record(input: RecordInput): void;
  flush(): Promise<void>;
  close(): Promise<void>;
}

export function normalizeRoutePattern(route: string): string;
export function redactHeaders(headers: Record<string, string>): Record<string, string>;
export function redactBody(body: unknown): unknown;

export interface Middleware {
  (req: any, res: any, next: () => void): void;
  client: APIMonClient;
}

export function apimonMiddleware(options: APIMonClientOptions | APIMonClient): Middleware;
export function apimonFastifyPlugin(fastify: any, options: APIMonClientOptions | APIMonClient, done: () => void): void;
export class ApimonInterceptor {
  constructor(options: APIMonClientOptions | APIMonClient);
  intercept(context: any, next: any): any;
}
