import { loginUrlFor } from "../utils/safeRedirect";

type RequestConfig = {
  params?: Record<string, string | number | boolean | undefined | null>;
  data?: unknown;
  headers?: Record<string, string>;
  responseType?: "json" | "blob" | "text";
};

type ApiResponse<T = any> = { data: T };

export type ApiError = Error & {
  response?: { status: number; data?: { detail?: string } };
};

/** Pull the backend's `detail` message out of a caught API error, if any. */
export function getErrorDetail(err: unknown): string | undefined {
  return (err as ApiError | undefined)?.response?.data?.detail;
}

const baseURL = import.meta.env.VITE_API_URL;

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

  const res = await fetch(buildUrl(path, config.params), {
    method,
    headers,
    body:
      config.data == null || method === "GET"
        ? undefined
        : config.data instanceof FormData
          ? config.data
          : JSON.stringify(config.data),
  });

  // A 401 from login/register means wrong credentials, not an expired session:
  // let the caller show the error instead of reloading the page (which drops the toast).
  const isCredentialCheck =
    path === "/auth/login" || path === "/auth/register" || path === "/auth/mfa/verify";
  if (res.status === 401 && !isCredentialCheck) {
    localStorage.removeItem("token");
    window.location.href = loginUrlFor(window.location);
  }

  let data: T | undefined;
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

  if (!res.ok) {
    const err = new Error(res.statusText) as ApiError;
    err.response = { status: res.status, data: data as { detail?: string } };
    throw err;
  }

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
