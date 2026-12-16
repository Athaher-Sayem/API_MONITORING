export interface User {
  id: string;
  name: string;
  email: string;
  role: "owner" | "admin" | "viewer";
  is_active: boolean;
  totp_enabled: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface Branding {
  product_name: string;
  tagline: string;
  accent: string;
  accent_2: string;
  powered_by: boolean;
  logo_url: string | null;
  favicon_url: string | null;
  license_status?: string | null;
}

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;
  requestId?: string | null;

  constructor(status: number, code: string, message: string, details?: unknown, requestId?: string | null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

let csrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

export function getCsrfToken(): string | null {
  return csrfToken;
}

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function applyBrandingTokens(branding: Pick<Branding, "accent" | "accent_2">): void {
  const root = document.documentElement;
  if (branding.accent) root.style.setProperty("--primary", branding.accent);
  if (branding.accent_2) root.style.setProperty("--primary-2", branding.accent_2);
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  rawBody?: BodyInit;
  auth?: boolean;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, rawBody, auth = true, headers, ...rest } = options;
  const method = (rest.method || "GET").toUpperCase();
  const finalHeaders = new Headers(headers);
  let payload: BodyInit | undefined = rawBody;
  if (body !== undefined) {
    finalHeaders.set("Content-Type", "application/json");
    payload = JSON.stringify(body);
  }
  if (auth && !["GET", "HEAD", "OPTIONS"].includes(method) && csrfToken) {
    finalHeaders.set("X-CSRF-Token", csrfToken);
  }
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...rest,
      method,
      body: payload,
      headers: finalHeaders,
      credentials: "include",
    });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the APIMon server. Check that it is running.");
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const envelope = typeof data === "object" && data !== null && "error" in data ? data.error : null;
    if (response.status === 401 && unauthorizedHandler) unauthorizedHandler();
    throw new ApiError(
      response.status,
      envelope?.code || "request_failed",
      envelope?.message || `Request failed with status ${response.status}`,
      envelope?.details,
      envelope?.request_id,
    );
  }
  return data as T;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong";
}
