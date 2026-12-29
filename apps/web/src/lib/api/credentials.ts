import { type AuthSession, apiClient, segment } from "./transport";

export type CredentialType =
  | "api_key"
  | "bearer_token"
  | "username_password"
  | "oauth_token"
  | "ssh_key"
  | "service_account"
  | "webhook_secret"
  | "browser_session";

export interface CredentialBindingInfo {
  installation_id: string;
  definition_id: string;
  slug: string;
  display_name: string;
  transport: string;
  scope: "personal" | "project" | "organization";
  auth_mode: string;
  binding_kind: "personal" | "service";
  connection_id?: string | null;
  status: string;
  account_label?: string | null;
  last_test_status?: string | null;
}

export interface BrowserSessionSummary {
  credential_id: string;
  name: string;
  scope: string;
  allowed_domains: string[];
  cookie_count: number;
  cookie_names: string[];
  source: string;
  synced_at: string;
  expires_at: string | null;
  is_revoked: boolean;
  installation_id?: string | null;
}

export interface BrowserCdpStatus {
  enabled: boolean;
  reachable: boolean;
  cdp_url: string;
  browser?: string | null;
  detail: string;
}

export interface CredentialItem {
  credential_id: string;
  name: string;
  credential_type: CredentialType;
  scope: "personal" | "organization" | "project";
  project_id: string | null;
  is_revoked: boolean;
  revoked?: boolean;
  version?: number;
  rotated_at?: string | null;
  created_at?: string;
  browser_meta?: BrowserSessionSummary | null;
  bindings?: CredentialBindingInfo[];
}

export function credentialsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: async (params?: { scope?: CredentialItem["scope"]; project_id?: string | null }) => {
      const items = await http.get<Array<CredentialItem & { revoked?: boolean }>>("/credentials", {
        scope: params?.scope,
        project_id: params?.project_id,
      });
      return items.map((c) => ({
        ...c,
        is_revoked: Boolean(c.is_revoked ?? c.revoked),
        bindings: Array.isArray(c.bindings) ? c.bindings : [],
      }));
    },
    create: (body: {
      name: string;
      credential_type: CredentialType;
      scope: CredentialItem["scope"];
      secret_payload: Record<string, string>;
      project_id?: string | null;
    }) => http.post<CredentialItem>("/credentials", body),
    rotate: (credentialId: string, secretPayload: Record<string, string>) =>
      http.post<CredentialItem & { reactivated_connections?: number }>(
        `/credentials/${segment(credentialId)}/rotate`,
        { secret_payload: secretPayload },
      ),
    revoke: (credentialId: string) =>
      http.post<{ credential_id: string; revoked: boolean }>(`/credentials/${segment(credentialId)}/revoke`),
  };
}

export interface BrowserSessionRefreshResponse {
  summary: BrowserSessionSummary;
  test_result?: {
    ok: boolean;
    installation_id?: string;
    status_code?: number;
    latency_ms?: number;
    diagnosis?: string;
    session_expired?: boolean;
    warnings?: string[];
    error?: string;
  } | null;
}

export function browserSessionApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    cdpStatus: (cdpUrl?: string) =>
      http.get<BrowserCdpStatus>("/credentials/browser-session/cdp-status", cdpUrl ? { cdp_url: cdpUrl } : undefined),
    syncCdp: (body: {
      name?: string;
      allowed_domains: string[];
      cdp_url?: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      connector_slug?: string | null;
      base_url?: string | null;
    }) => http.post<BrowserSessionSummary>("/credentials/browser-session/sync-cdp", body),
    importSession: (body: {
      name?: string;
      allowed_domains: string[];
      source_format: "cookie_header" | "curl" | "storage_state";
      payload: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      connector_slug?: string | null;
      base_url?: string | null;
    }) => http.post<BrowserSessionSummary>("/credentials/browser-session/import", body),
    refresh: (body: {
      mode: "cdp" | "import";
      credential_id?: string | null;
      installation_id?: string | null;
      allowed_domains?: string[] | null;
      cdp_url?: string;
      source_format?: "cookie_header" | "curl" | "storage_state" | null;
      payload?: string | null;
      user_confirmed: boolean;
      run_test?: boolean;
    }) => http.post<BrowserSessionRefreshResponse>("/credentials/browser-session/refresh", body),
    meta: (credentialId: string) =>
      http.get<BrowserSessionSummary>(`/credentials/${segment(credentialId)}/browser-session/meta`),
  };
}
