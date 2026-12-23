import { type AuthSession, apiClient, segment } from "./transport";

export interface ConnectorDefinitionItem {
  definition_id: string;
  scope: "personal" | "project" | "organization";
  project_id?: string | null;
  slug: string;
  display_name: string;
  description: string;
  transport: "streamable_http" | "stdio" | "http_session" | "smtp";
  endpoint_url: string | null;
  stdio_command: string | null;
  stdio_args: string[];
  stdio_env_allowlist: string[];
  auth_type: "none" | "api_key" | "bearer" | "oauth" | "browser_session";
  api_key_header: string;
  oauth_config: Record<string, unknown>;
  enabled: boolean;
}

export interface ConnectorInstallationItem {
  installation_id: string;
  definition_id: string;
  scope: "personal" | "project" | "organization";
  project_id: string | null;
  auth_mode: "none" | "personal_secret" | "member_personal" | "member_oauth" | "org_service_identity";
  service_credential_id: string | null;
  tool_policies?: Record<string, string>;
  enabled: boolean;
  revoked_at: string | null;
  cached_tools: Array<{ name: string; remote_name: string; description?: string; mutating?: boolean }>;
  last_tested_at: string | null;
  last_test_status: string | null;
  last_test_error: string | null;
}

export interface ConnectorConnectionItem {
  connection_id: string;
  installation_id: string;
  principal_id: string;
  credential_id: string | null;
  status: "active" | "expired" | "revoked" | "error";
  account_label: string | null;
  scopes: string[];
  token_expires_at: string | null;
  revoked_at: string | null;
}

export interface ConnectorBundleItem {
  installation: ConnectorInstallationItem;
  definition: ConnectorDefinitionItem;
  my_connection: ConnectorConnectionItem | null;
}

export interface ConnectorCatalogTemplateItem {
  template_id: string;
  slug: string;
  display_name: string;
  description: string;
  category: string;
  category_label: string;
  brand_key: string;
  source_badge: string;
  transport: ConnectorDefinitionItem["transport"];
  endpoint_url: string;
  auth_type: ConnectorDefinitionItem["auth_type"];
  endpoint_editable: boolean;
  endpoint_label: string;
  endpoint_placeholder: string;
  account_label: string;
  account_placeholder: string;
  credential_label: string;
  credential_placeholder: string;
  requires_policy_note?: string | null;
}

export interface ConnectorGrantItem {
  grant_id: string;
  installation_id: string;
  principal_id: string | null;
  project_id: string | null;
  allowed_tools: string[];
  tool_policies: Record<string, string>;
  max_calls_per_run: number;
  enabled: boolean;
  revoked_at: string | null;
}

export function connectorsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    catalog: () => http.get<ConnectorCatalogTemplateItem[]>("/connectors/catalog"),
    listDefinitions: () => http.get<ConnectorDefinitionItem[]>("/connectors/definitions"),
    listInstallations: () => http.get<ConnectorBundleItem[]>("/connectors/installations"),
    createDefinition: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      slug: string;
      display_name: string;
      description?: string;
      transport: "streamable_http" | "stdio" | "http_session" | "smtp";
      endpoint_url?: string | null;
      stdio_command?: string | null;
      stdio_args?: string[];
      stdio_env_allowlist?: string[];
      auth_type: "none" | "api_key" | "bearer" | "oauth" | "browser_session";
      api_key_header?: string;
      oauth_config?: Record<string, unknown>;
    }) => http.post<ConnectorDefinitionItem>("/connectors/definitions", body),
    createInstallation: (body: {
      definition_id: string;
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      auth_mode?: ConnectorInstallationItem["auth_mode"];
      service_credential_id?: string | null;
    }) => http.post<ConnectorInstallationItem>("/connectors/installations", body),
    updateInstallation: (
      installationId: string,
      body: { enabled?: boolean; tool_policies?: Record<string, string> },
    ) =>
      http.patch<ConnectorInstallationItem>(`/connectors/installations/${segment(installationId)}`, body),
    revokeInstallation: (installationId: string) => http.delete<void>(`/connectors/installations/${segment(installationId)}`),
    testInstallation: (installationId: string) =>
      http.post<{ ok: boolean; tool_count?: number; error?: string; tools: ConnectorInstallationItem["cached_tools"] }>(`/connectors/installations/${segment(installationId)}/test`),
    connectPersonal: (
      installationId: string,
      body: { credential_id?: string | null; secret_payload?: Record<string, string>; account_label?: string },
    ) =>
      http.post<ConnectorConnectionItem>(`/connectors/installations/${segment(installationId)}/connect`, body),
    revokeConnection: (connectionId: string) => http.delete<void>(`/connectors/connections/${segment(connectionId)}`),
    listGrants: (installationId?: string) =>
      http.get<ConnectorGrantItem[]>("/connectors/grants", { installation_id: installationId }),
    createGrant: (body: {
      installation_id: string;
      principal_id?: string | null;
      project_id?: string | null;
      allowed_tools?: string[];
      tool_policies?: Record<string, "allow" | "ask" | "deny">;
      max_calls_per_run?: number;
    }) => http.post<{ grant_id: string }>("/connectors/grants", body),
    revokeGrant: (grantId: string) => http.delete<void>(`/connectors/grants/${segment(grantId)}`),
    startOAuth: (installationId: string, redirectUri: string) =>
      http.post<{ authorization_url: string; state: string }>(`/connectors/installations/${segment(installationId)}/oauth/start`, { redirect_uri: redirectUri }),
    completeOAuth: (installationId: string, body: { code: string; state: string; redirect_uri: string; account_label?: string }) =>
      http.post<ConnectorConnectionItem>(`/connectors/installations/${segment(installationId)}/oauth/complete`, body),
  };
}
