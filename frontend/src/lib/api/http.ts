/**
 * Transport for the private /app API. In MOCK mode (see MOCK_MODE below) requests go
 * to an in-browser fake backend seeded with the fictional fixture candidate; otherwise to
 * NEXT_PUBLIC_API_URL. Nothing here logs request or response bodies: they can hold contact details.
 */
import type { ApiErrorBody } from "./types";
import { getToken } from "../session";

export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

/**
 * Mock mode: NEXT_PUBLIC_API_MOCK=1 turns it on, 0 turns it off. Unset, it is on only in development
 * (`next dev`): a production build that forgot the variable must never silently serve a fake backend that
 * accepts any password, so it calls NEXT_PUBLIC_API_URL instead. A demo deploy sets NEXT_PUBLIC_API_MOCK=1.
 */
const MOCK_FLAG = process.env.NEXT_PUBLIC_API_MOCK;
export const MOCK_MODE = MOCK_FLAG === "1" || (MOCK_FLAG !== "0" && process.env.NODE_ENV !== "production");

export type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export type ApiRequest = {
  method: Method;
  path: string;
  query?: Record<string, string | undefined>;
  json?: unknown;
  form?: FormData;
  /** "pdf" asks for `application/pdf` and returns the body as a Blob on success (errors are still JSON). */
  accept?: "json" | "pdf";
  token: string | null;
};

export type ApiResponse = {
  status: number;
  headers: Headers;
  body: unknown;
};

export class ApiError extends Error {
  readonly status: number;
  readonly body: ApiErrorBody;
  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
  get code(): ApiErrorBody["error"] {
    return this.body.error;
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

/** The auth provider registers this so an expired or logged-out token sends the user to /login. */
export function setUnauthorizedHandler(fn: UnauthorizedHandler | null): void {
  onUnauthorized = fn;
}

function buildPath(path: string, query?: Record<string, string | undefined>): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined) params.set(k, v);
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

async function realTransport(req: ApiRequest): Promise<ApiResponse> {
  const wantPdf = req.accept === "pdf";
  const headers: Record<string, string> = { Accept: wantPdf ? "application/pdf, application/json" : "application/json" };
  if (req.token) headers.Authorization = `Bearer ${req.token}`;
  let body: BodyInit | undefined;
  if (req.form) body = req.form;
  else if (req.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(req.json);
  }
  const res = await fetch(`${API_URL}${buildPath(req.path, req.query)}`, {
    method: req.method,
    headers,
    body,
    cache: "no-store",
    credentials: "omit",
  });
  if (wantPdf && res.ok) return { status: res.status, headers: res.headers, body: await res.blob() };
  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }
  return { status: res.status, headers: res.headers, body: parsed };
}

function asErrorBody(status: number, body: unknown): ApiErrorBody {
  if (body && typeof body === "object" && "error" in body && "message" in body) {
    return body as ApiErrorBody;
  }
  return {
    error: status === 401 ? "unauthorized" : "internal_error",
    message:
      status === 401
        ? "Your session has ended. Log in again."
        : "Something went wrong. Try again.",
  };
}

const NETWORK_ERROR: ApiErrorBody = {
  error: "upstream_unavailable",
  message: "Could not reach ProofCV. Check your connection and try again; the server may be waking up.",
};

/** Sends one request and returns the parsed body, or throws ApiError. */
export async function send<T>(req: Omit<ApiRequest, "token">): Promise<{ data: T; headers: Headers }> {
  const full: ApiRequest = { ...req, token: getToken() };
  const isAuthCall = req.path === "/app/auth/login" || req.path === "/app/auth/signup";
  if (!full.token && !isAuthCall) {
    // No session: answer locally instead of sending a request that can only fail.
    if (onUnauthorized) onUnauthorized();
    throw new ApiError(401, asErrorBody(401, null));
  }
  let res: ApiResponse;
  try {
    if (MOCK_MODE) {
      const { mockTransport } = await import("./mock/server");
      res = await mockTransport(full);
    } else {
      res = await realTransport(full);
    }
  } catch {
    throw new ApiError(0, NETWORK_ERROR);
  }
  if (res.status >= 200 && res.status < 300) {
    return { data: res.body as T, headers: res.headers };
  }
  const err = new ApiError(res.status, asErrorBody(res.status, res.body));
  if (res.status === 401 && !isAuthCall && onUnauthorized) onUnauthorized();
  throw err;
}
