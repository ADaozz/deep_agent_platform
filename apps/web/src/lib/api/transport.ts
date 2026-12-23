export interface TenantSpace {
  tenant_id: string;
  role: string;
  tenant_name: string;
  tenant_slug: string;
  workspace_id: string;
  is_personal?: boolean;
}

export interface AuthSession {
  token: string;
  principalId: string;
  email: string;
  displayName: string;
  tenantId: string;
  workspaceId: string;
  tenantName?: string;
  role?: string;
  spaces?: TenantSpace[];
}

export const API_BASE = "/api/v1";

export function authHeaders(session: Pick<AuthSession, "token" | "tenantId">): HeadersInit {
  return {
    Authorization: `Bearer ${session.token}`,
    "X-Tenant-Id": session.tenantId,
  };
}

export const TENANT_ACCESS_REVOKED_EVENT = "dap:tenant-access-revoked";
export const AUTH_EXPIRED_EVENT = "dap:auth-expired";

function extractApiErrorMessage(raw: string, status: number): string {
  const trimmed = raw.trim();
  if (!trimmed) return `请求失败 (${status})`;
  if (trimmed.startsWith("{")) {
    try {
      const parsed = JSON.parse(trimmed) as { detail?: unknown; message?: unknown; error?: unknown };
      const detail = parsed.detail ?? parsed.message ?? parsed.error;
      if (typeof detail === "string" && detail.trim()) return detail.trim();
      if (Array.isArray(detail)) {
        const messages = detail.map((issue) => issue?.msg).filter((msg) => typeof msg === "string");
        if (messages.length) return messages.join("、");
      }
      return `请求失败 (${status})`;
    } catch {
      // Fall back to raw text when not valid JSON.
    }
  }
  return trimmed;
}

export class HttpError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }

  get retryable() {
    return this.status >= 500 || [408, 425, 429].includes(this.status);
  }
}

export async function request(url: string, init?: RequestInit): Promise<Response> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const body = await resp.text().catch(() => "");
    const message = extractApiErrorMessage(body, resp.status);
    if (
      resp.status === 401 &&
      typeof window !== "undefined" &&
      new Headers(init?.headers).has("Authorization")
    ) {
      window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT));
    }
    if (
      resp.status === 403 &&
      typeof window !== "undefined" &&
      /is not a member of tenant|tenant .* not found/i.test(message)
    ) {
      const tenantId = new Headers(init?.headers).get("X-Tenant-Id");
      window.dispatchEvent(new CustomEvent(TENANT_ACCESS_REVOKED_EVENT, { detail: { tenantId } }));
      throw new HttpError(resp.status, "当前工作空间已变更或权限已失效，正在切换回可用空间…");
    }
    throw new HttpError(resp.status, message);
  }
  return resp;
}

export async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await request(url, init);
  return resp.status === 204 ? (undefined as T) : resp.json();
}

/** Route parameters are single path segments. Keep resource IDs out of query syntax. */
export function segment(id: string) {
  if (id === "." || id === "..") throw new Error("无效的资源编号");
  return encodeURIComponent(id);
}

export function apiClient(session: AuthSession) {
  const headers = authHeaders(session);
  function send<T>(method: string, path: string, data?: unknown, signal?: AbortSignal) {
    if (data === undefined || data instanceof FormData) {
      return jsonRequest<T>(API_BASE + path, { method, headers, body: data, signal });
    }
    return jsonRequest<T>(API_BASE + path, {
      method, headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(data), signal,
    });
  }
  return {
    get: <T>(path: string, params?: Query, signal?: AbortSignal) => jsonRequest<T>(API_BASE + path + query(params), { headers, signal }),
    raw: (path: string, params?: Query, signal?: AbortSignal) => request(API_BASE + path + query(params), { headers, signal }),
    post: <T>(path: string, data?: unknown, signal?: AbortSignal) => send<T>("POST", path, data, signal),
    put: <T>(path: string, data?: unknown) => send<T>("PUT", path, data),
    patch: <T>(path: string, data: unknown) => send<T>("PATCH", path, data),
    delete: <T = void>(path: string, params?: Query) => send<T>("DELETE", path + query(params)),
  };
}

type Query = Record<string, string | number | boolean | undefined | null>;

function query(values?: Query) {
  if (!values) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value != null && value !== "") params.set(key, String(value));
  }
  return params.size ? `?${params}` : "";
}
