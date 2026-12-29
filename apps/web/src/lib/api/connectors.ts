import { type AuthSession, apiClient, segment } from "./transport";

export interface ConnectorDefinitionItem {
  definition_id: string;
  scope: "personal" | "project" | "organization";
  project_id?: string | null;
  slug: string;
  display_name: string;
  description: string;
  transport: "streamable_http" | "stdio" | "http_session" | "http_api" | "smtp";
  endpoint_url: string | null;
  stdio_command: string | null;
  stdio_args: string[];
  stdio_env_allowlist: string[];
  auth_type: "none" | "api_key" | "bearer" | "basic" | "oauth" | "browser_session";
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

export interface HttpScenarioPresetItem {
  scenario_id: string;
  entry_group: "web_collect" | "api_request";
  category: string;
  category_label: string;
  display_name: string;
  short_label: string;
  description: string;
  brand_key: string;
  recommended_auth_mode: "browser_session" | "http_api" | "none";
  supported_auth_modes: string[];
  default_domains: string[];
  login_url: string | null;
  default_probe_url: string | null;
  default_method: string;
  default_url_template: string;
  default_parse_mode: "auto" | "json" | "html_text" | "raw";
  spa_warning_hint?: string | null;
  default_api_key_header?: string;
  supports_shared_scope: boolean;
}

export interface HttpPreflightCandidate {
  installation_id: string;
  definition_id: string;
  slug: string;
  display_name: string;
  transport: "http_session" | "http_api";
  auth_type: ConnectorDefinitionItem["auth_type"];
  auth_mode: ConnectorInstallationItem["auth_mode"];
  scope: "personal" | "project" | "organization";
  project_id: string | null;
  endpoint_url: string | null;
  probe_url: string | null;
  allowed_domains: string[];
  scenario_id: string | null;
  connection_id: string | null;
  credential_id: string | null;
  connection_status: "active" | "expired" | "missing" | "service_active" | "none" | "error" | "revoked";
  last_test_status: string | null;
  last_test_error: string | null;
  last_tested_at: string | null;
  browser_meta?: {
    credential_id: string;
    allowed_domains: string[];
    cookie_count: number;
    synced_at: string;
    expires_at: string | null;
  } | null;
  matches_target: boolean;
  scope_allowed: boolean;
  restriction_reason?: string;
}

export interface ConnectorTestResult {
  ok: boolean;
  installation_id?: string;
  slug?: string;
  status_code?: number;
  latency_ms?: number;
  diagnosis?: string;
  session_expired?: boolean;
  auth_expired?: boolean;
  warnings?: string[];
  tool_count?: number;
  error?: string;
  tools: ConnectorInstallationItem["cached_tools"];
}

export interface HttpPreflightResult {
  status:
    | "ready"
    | "public_ready"
    | "missing_connector"
    | "missing_credential"
    | "session_expired"
    | "auth_failed"
    | "forbidden"
    | "network_error";
  recommended_action: "none" | "add_credential" | "refresh_chrome_session" | "reconnect_credential" | "check_network";
  message: string;
  scenario_id: string | null;
  target_host: string | null;
  target_domains: string[];
  login_url: string | null;
  recommended_auth_mode: "browser_session" | "http_api" | "none";
  forbid_personal: boolean;
  cdp_status: {
    enabled: boolean;
    reachable: boolean;
    cdp_url?: string;
    browser?: string | null;
    detail?: string;
  };
  selected_connector: HttpPreflightCandidate | null;
  test_result: ConnectorTestResult | null;
  warnings: string[];
  candidates: HttpPreflightCandidate[];
  scope_restricted_candidates: HttpPreflightCandidate[];
}

export function connectorsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    catalog: () => http.get<ConnectorCatalogTemplateItem[]>("/connectors/catalog"),
    httpScenarios: (entryGroup?: "web_collect" | "api_request") =>
      http.get<HttpScenarioPresetItem[]>("/connectors/http-scenarios", entryGroup ? { entry_group: entryGroup } : undefined),
    httpPreflight: (body: {
      scenario_id?: string | null;
      target_url?: string | null;
      connector_id?: string | null;
      workflow_visibility?: "personal" | "project" | "tenant";
      project_id?: string | null;
      run_live_test?: boolean;
    }) => http.post<HttpPreflightResult>("/connectors/http-preflight", body),
    listDefinitions: () => http.get<ConnectorDefinitionItem[]>("/connectors/definitions"),
    listInstallations: () => http.get<ConnectorBundleItem[]>("/connectors/installations"),
    createDefinition: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      slug: string;
      display_name: string;
      description?: string;
      transport: ConnectorDefinitionItem["transport"];
      endpoint_url?: string | null;
      stdio_command?: string | null;
      stdio_args?: string[];
      stdio_env_allowlist?: string[];
      auth_type: ConnectorDefinitionItem["auth_type"];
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
      http.post<ConnectorTestResult>(`/connectors/installations/${segment(installationId)}/test`),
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
