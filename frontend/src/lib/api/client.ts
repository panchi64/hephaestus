/** The typed REST client. A non-2xx throws an {@link ApiError}, and a `401`/`423` also
 *  expires the session. */
import { API_BASE } from "~/lib/config";
import { setBackendReachable } from "~/lib/stores/connectivity";
import { getProjectScope } from "./projectScope";
import { clearToken, getToken } from "./token";

/** `fetch` that records backend reachability: any response counts, even a 4xx/5xx, and a
 *  deliberate abort (per-call timeout) is not a connectivity signal. */
async function trackedFetch(
  input: string,
  init?: RequestInit,
): Promise<Response> {
  try {
    const res = await fetch(input, init);
    setBackendReachable(true);
    return res;
  } catch (err) {
    if (!(err instanceof DOMException && err.name === "AbortError")) {
      setBackendReachable(false);
    }
    throw err;
  }
}

export interface ApiError {
  status: number;
  detail: string;
  /** The input the backend blamed (`detail: {field, message}`), so a form can attach
   *  `detail` to that control. */
  field?: string;
  /** The whole JSON body, for a refusal that carries data beside its `detail`. */
  body?: unknown;
}

export function isApiError(value: unknown): value is ApiError {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    "detail" in value
  );
}

let onExpire: (() => void) | null = null;

/** Register what happens when the backend rejects our token (401/423). */
export function setExpireHandler(fn: () => void): void {
  onExpire = fn;
}

/** The one reaction to a rejected token, also for callers that can't go through `request()`,
 *  such as the run stream in `~/lib/stream/runStream`. */
export function handleAuthFailure(): void {
  clearToken();
  onExpire?.();
}

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  // The one place the project scope is attached. Without the header the backend uses its
  // stored active project.
  const scope = getProjectScope();
  if (scope) headers["X-Heph-Project"] = scope;
  return headers;
}

/** The `{field, message}` detail of a route that blames one input; null for any other shape. */
function fieldDetail(body: unknown): { field: string; message: string } | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail))
    return null;
  const { field, message } = detail as { field?: unknown; message?: unknown };
  if (typeof field !== "string" || typeof message !== "string") return null;
  return { field, message };
}

/** `detail` as one string. It is a string from our `HTTPException`s, a `{field, message}`
 *  object for a field rejection, and a `{loc, msg}` array from FastAPI's request validation. */
function normalizeDetail(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  const named = fieldDetail(body);
  if (named) return named.message;
  if (Array.isArray(detail) && detail.length > 0) {
    const messages = detail
      .map((entry) => {
        if (!entry || typeof entry !== "object") return null;
        const { loc, msg } = entry as { loc?: unknown; msg?: unknown };
        if (typeof msg !== "string") return null;
        const field = Array.isArray(loc) ? loc[loc.length - 1] : undefined;
        return field !== undefined && field !== null ? `${field}: ${msg}` : msg;
      })
      .filter((m): m is string => m !== null);
    if (messages.length > 0) return messages.join("; ");
  }
  return fallback;
}

/** What a refused response says, for the streams that read their own body. */
export async function toApiError(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  let field: string | undefined;
  let body: unknown;
  try {
    body = await res.json();
    detail = normalizeDetail(body, detail);
    field = fieldDetail(body)?.field;
  } catch {
    /* non-JSON error body — keep the status text */
  }
  return { status: res.status, detail, field, body };
}

export interface RequestOptions {
  /** Abort the request when this signal fires (e.g. a per-call timeout). */
  signal?: AbortSignal;
  /** Sent beside the auth header, e.g. the plugin window a bridge call speaks for. */
  headers?: Record<string, string>;
}

/** Every request goes through here: bearer auth, the 401/423 handling, and a refusal
 *  thrown as an {@link ApiError}. Resolves with a successful response, its body unread. */
async function send(
  method: string,
  path: string,
  body?: BodyInit,
  opts?: RequestOptions,
): Promise<Response> {
  const res = await trackedFetch(`${API_BASE}${path}`, {
    method,
    headers: authHeaders(opts?.headers),
    credentials: "omit",
    signal: opts?.signal,
    body,
  });
  if (res.status === 401 || res.status === 423) handleAuthFailure();
  if (!res.ok) throw await toApiError(res);
  return res;
}

function sendJson(
  method: string,
  path: string,
  body?: unknown,
  opts?: RequestOptions,
): Promise<Response> {
  if (body === undefined) return send(method, path, undefined, opts);
  return send(method, path, JSON.stringify(body), {
    ...opts,
    headers: { ...opts?.headers, "Content-Type": "application/json" },
  });
}

/** Empty-body successes (204 No Content, 202 Accepted for async work) carry no JSON, so
 *  the text is parsed only when there is some. */
async function parsed<T>(res: Response): Promise<T> {
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  opts?: RequestOptions,
): Promise<T> {
  return parsed<T>(await sendJson(method, path, body, opts));
}

/** Send a multipart form (file upload). The browser sets the multipart
 *  Content-Type+boundary itself, so we must NOT set it here. */
async function sendForm<T>(
  method: string,
  path: string,
  form: FormData,
): Promise<T> {
  return parsed<T>(await send(method, path, form));
}

export const api = {
  get: <T>(path: string, opts?: RequestOptions) =>
    request<T>("GET", path, undefined, opts),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>("POST", path, body, opts),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  del: <T = void>(path: string) => request<T>("DELETE", path),
  /** POST a multipart form (file upload). */
  postForm: <T>(path: string, form: FormData) =>
    sendForm<T>("POST", path, form),
  /** PUT a multipart form at a caller-chosen address. */
  putForm: <T>(path: string, form: FormData) => sendForm<T>("PUT", path, form),
  /** The raw `Response` of a GET, for a caller that needs its headers. */
  getResponse: (path: string): Promise<Response> => send("GET", path),
  /** Fetch raw bytes (auth-gated content like artifacts) for a blob URL. */
  async getBlob(path: string): Promise<Blob> {
    return (await api.getResponse(path)).blob();
  },
  /** `getResponse` for a POST of JSON. For a file made on request, whose headers describe it
   *  and whose bytes may be longer than a JavaScript string can be. */
  postForResponse: (path: string, body?: unknown): Promise<Response> =>
    sendJson("POST", path, body),
};
