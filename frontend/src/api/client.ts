import { tellOtherTabs } from "../utils/otherTabs";
import { loginUrlFor } from "../utils/safeRedirect";

type RequestConfig = {
  params?: Record<string, string | number | boolean | undefined | null>;
  data?: unknown;
  headers?: Record<string, string>;
  responseType?: "json" | "blob" | "text";
  timeout?: number;
};

type ApiResponse<T = any> = { data: T };

export type ApiError = Error & {
  response?: { status: number; data?: { detail?: string } };
};

/** Pull the backend's `detail` message out of a caught API error, if any. */
export function getErrorDetail(err: unknown): string | undefined {
  return (err as ApiError | undefined)?.response?.data?.detail;
}

/** FastAPI answers a 422 with a list of field errors: every caller wants text. */
export function detailText(detail: unknown): string | undefined {
  if (!Array.isArray(detail)) return typeof detail === "string" ? detail : undefined;
  return detail.map((e) => String(e?.msg ?? "").replace(/^Value error, /, "")).join(". ");
}

const TOO_SLOW = "This is taking too long. Try again.";
export const READ_TIMEOUT = 30_000;
/** Writes, uploads, AI calls and PDFs: longer than any of them should take. */
export const WORK_TIMEOUT = 180_000;

/** A time limit for one request. `push` restarts the clock (a stream that is still
 * talking), `error` turns the abort into a message for the user. */
export function deadline(ms: number) {
  const controller = new AbortController();
  const start = () => setTimeout(() => controller.abort(), ms);
  let timer = start();
  return {
    signal: controller.signal,
    push() {
      clearTimeout(timer);
      timer = start();
    },
    stop: () => clearTimeout(timer),
    error(cause: unknown) {
      if (!controller.signal.aborted) return cause;
      const err = new Error(TOO_SLOW) as ApiError;
      err.response = { status: 408, data: { detail: TOO_SLOW } };
      return err;
    },
  };
}

const baseURL = import.meta.env.VITE_API_URL;
// Set by the first 401: requests that follow it go out with no token and also redirect.
let sessionExpired = false;

export function buildUrl(path: string, params?: RequestConfig["params"]) {
  const url = new URL(path, baseURL.endsWith("/") ? baseURL : `${baseURL}/`);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value != null) url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

async function request<T = any>(
  method: string,
  path: string,
  config: RequestConfig = {},
): Promise<ApiResponse<T>> {
  const headers: Record<string, string> = { ...config.headers };
  const token = localStorage.getItem("token");
  if (token) headers.Authorization = `Bearer ${token}`;

  const isFormData = config.data instanceof FormData;
  const hasJsonBody = config.data != null && !isFormData && method !== "GET";
  if (isFormData) {
    delete headers["Content-Type"];
  } else if (hasJsonBody && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const slow = method === "GET" && config.responseType !== "blob" ? READ_TIMEOUT : WORK_TIMEOUT;
  const limit = deadline(config.timeout ?? slow);
  let res: Response;
  let data: T | undefined;
  try {
    res = await fetch(buildUrl(path, config.params), {
      method,
      headers,
      body:
        config.data == null || method === "GET"
          ? undefined
          : config.data instanceof FormData
            ? config.data
            : JSON.stringify(config.data),
      signal: limit.signal,
    });

    // A 401 from login/register means wrong credentials, not an expired session:
    // let the caller show the error instead of reloading the page (which drops the toast).
    const isCredentialCheck =
      path === "/auth/login" || path === "/auth/register" || path === "/auth/mfa/verify";
    if (res.status === 401 && !isCredentialCheck) {
      localStorage.removeItem("token");
      const url = loginUrlFor(window.location);
      // Someone who was signed in is told why they are looking at the login page.
      sessionExpired ||= !!token;
      window.location.href = sessionExpired
        ? `${url}${url.includes("?") ? "&" : "?"}reason=expired`
        : url;
    }

    if (config.responseType === "blob") {
      data = (await res.blob()) as T;
    } else {
      const text = await res.text();
      if (text) {
        try {
          data = JSON.parse(text) as T;
        } catch {
          data = text as T;
        }
      }
    }
  } catch (e) {
    throw limit.error(e);
  } finally {
    limit.stop();
  }

  if (!res.ok) {
    const body = data as { detail?: unknown } | undefined;
    if (body?.detail) body.detail = detailText(body.detail);
    const err = new Error(res.statusText) as ApiError;
    err.response = { status: res.status, data: data as { detail?: string } };
    throw err;
  }

  if (method !== "GET") tellOtherTabs();
  return { data: data as T };
}

const api = {
  get: <T = any>(path: string, config?: RequestConfig) => request<T>("GET", path, config),
  post: <T = any>(path: string, data?: unknown, config?: RequestConfig) =>
    request<T>("POST", path, { ...config, data }),
  put: <T = any>(path: string, data?: unknown, config?: RequestConfig) =>
    request<T>("PUT", path, { ...config, data }),
  patch: <T = any>(path: string, data?: unknown, config?: RequestConfig) =>
    request<T>("PATCH", path, { ...config, data }),
  delete: <T = any>(path: string, config?: RequestConfig) => request<T>("DELETE", path, config),
};

export function authHeaders(): Record<string, string> {
  const token = localStorage.getItem("token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export default api;
