import { type AuthSession, apiClient, segment } from "./transport";

export interface CredentialItem {
  credential_id: string;
  name: string;
  credential_type: "api_key" | "oauth_token" | "service_account" | "webhook_secret" | "browser_session";
  scope: "personal" | "organization" | "project";
  project_id: string | null;
  is_revoked: boolean;
  revoked?: boolean;
  version?: number;
  rotated_at?: string | null;
  created_at?: string;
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
      }));
    },
    create: (body: {
      name: string;
      credential_type: CredentialItem["credential_type"];
      scope: CredentialItem["scope"];
      secret_payload: Record<string, string>;
      project_id?: string | null;
    }) => http.post<CredentialItem>("/credentials", body),
    rotate: (credentialId: string, secretPayload: Record<string, string>) =>
      http.post<CredentialItem>(`/credentials/${segment(credentialId)}/rotate`, { secret_payload: secretPayload }),
    revoke: (credentialId: string) =>
      http.post<{ credential_id: string; revoked: boolean }>(`/credentials/${segment(credentialId)}/revoke`),
  };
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

export function browserSessionApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    syncCdp: (body: {
      name?: string;
      allowed_domains: string[];
      cdp_url?: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      base_url?: string | null;
    }) => http.post<BrowserSessionSummary>("/credentials/browser-session/sync-cdp", body),
    importSession: (body: {
      name?: string;
      allowed_domains: string[];
      source_format: "cookie_header" | "curl" | "storage_state";
      payload: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      base_url?: string | null;
    }) => http.post<BrowserSessionSummary>("/credentials/browser-session/import", body),
    meta: (credentialId: string) =>
      http.get<BrowserSessionSummary>(`/credentials/${segment(credentialId)}/browser-session/meta`),
  };
}
