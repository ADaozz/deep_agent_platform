import { type AuthSession, apiClient, segment } from "./transport";

export type ResourceScopeType = "organization" | "personal" | "project";

export type ResourceLinkAction = "discover" | "read" | "use" | "edit" | "manage" | "share";

export type LinkableResourceType =
  | "knowledge_space"
  | "skill"
  | "connector"
  | "workflow"
  | "group";

export interface SecurityPolicyItem {
  policy_id: string;
  tenant_id: string;
  scope_type: "organization" | "project";
  project_id: string | null;
  allow_member_project_creation: boolean | null;
  allow_personal_connectors: boolean | null;
  allow_stdio_mcp: boolean | null;
  allowed_model_ids: string[] | null;
  blocked_tool_patterns: string[];
  blocked_connector_targets: string[];
  max_workflow_loop_iterations: number | null;
  enforce_credential_reveal_ban: boolean;
  updated_by?: string | null;
  updated_at?: string | null;
}

export interface EffectiveSecurityPolicy {
  tenant_id: string;
  project_id: string | null;
  allow_member_project_creation: boolean;
  allow_personal_connectors: boolean;
  allow_stdio_mcp: boolean;
  allowed_model_ids: string[] | null;
  blocked_tool_patterns: string[];
  blocked_connector_targets: string[];
  max_workflow_loop_iterations: number;
  enforce_credential_reveal_ban: boolean;
}

export interface EffectiveAuthz {
  tenant_id: string;
  principal_id: string;
  org_role: "org_owner" | "org_admin" | "member" | string;
  org_permissions: Record<string, boolean>;
  project_id: string | null;
  project_role: "project_owner" | "project_admin" | "editor" | "viewer" | null;
  project_permissions: Record<string, boolean>;
  effective_policy: EffectiveSecurityPolicy;
}

export interface GovernanceProjectDirectoryItem {
  project_id: string;
  tenant_id: string;
  workspace_id: string;
  name: string;
  description: string;
  archived: boolean;
  pending_owner_reassignment: boolean;
  member_count: number;
  owner_count: number;
}

export interface ResourceLinkItem {
  link_id: string;
  tenant_id: string;
  resource_type: LinkableResourceType;
  resource_id: string;
  source_scope_type: ResourceScopeType;
  source_project_id: string | null;
  target_project_id: string;
  granted_actions: ResourceLinkAction[];
  pinned_version: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export function fetchEffectiveAuthz(session: AuthSession, projectId?: string | null): Promise<EffectiveAuthz> {
  return apiClient(session).get("/authz/effective", { project_id: projectId });
}

export function fetchOrgPolicy(
  session: AuthSession,
): Promise<{ policy: SecurityPolicyItem; effective: EffectiveSecurityPolicy }> {
  return apiClient(session).get("/policies/org");
}

export function updateOrgPolicy(
  session: AuthSession,
  body: Partial<Omit<EffectiveSecurityPolicy, "tenant_id" | "project_id" | "enforce_credential_reveal_ban">>,
): Promise<{ policy: SecurityPolicyItem; effective: EffectiveSecurityPolicy }> {
  return apiClient(session).put("/policies/org", body);
}

export function fetchProjectPolicy(
  session: AuthSession,
  projectId: string,
): Promise<{
  org_policy: SecurityPolicyItem;
  project_policy: SecurityPolicyItem | null;
  effective: EffectiveSecurityPolicy;
}> {
  return apiClient(session).get(`/policies/projects/${segment(projectId)}`);
}

export function updateProjectPolicy(
  session: AuthSession,
  projectId: string,
  body: Partial<Pick<SecurityPolicyItem, "allow_personal_connectors" | "allow_stdio_mcp" | "allowed_model_ids"
    | "blocked_tool_patterns" | "blocked_connector_targets" | "max_workflow_loop_iterations">>,
): Promise<{
  org_policy: SecurityPolicyItem;
  project_policy: SecurityPolicyItem;
  effective: EffectiveSecurityPolicy;
}> {
  return apiClient(session).put(`/policies/projects/${segment(projectId)}`, body);
}

export function fetchGovernanceProjectDirectory(
  session: AuthSession,
  includeArchived = true,
): Promise<GovernanceProjectDirectoryItem[]> {
  return apiClient(session).get("/tenants/projects/directory", { include_archived: includeArchived });
}

export function governanceArchiveProject(
  session: AuthSession,
  projectId: string,
  archived = true,
): Promise<{ project_id: string; archived: boolean; pending_owner_reassignment: boolean }> {
  return apiClient(session).post(`/projects/${segment(projectId)}/governance/archive`, { archived });
}

export function governanceReassignProjectOwner(
  session: AuthSession,
  projectId: string,
  newOwnerPrincipalId: string,
): Promise<{ project_id: string; principal_id: string; role: string }> {
  return apiClient(session).post(`/projects/${segment(projectId)}/governance/reassign-owner`, { new_owner_principal_id: newOwnerPrincipalId });
}

export function resourceLinksApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (params?: {
      resource_type?: LinkableResourceType;
      resource_id?: string;
      target_project_id?: string;
    }) => {
      return http.get<ResourceLinkItem[]>("/resource-links", {
        resource_type: params?.resource_type,
        resource_id: params?.resource_id,
        target_project_id: params?.target_project_id,
      });
    },
    create: (body: {
      resource_type: LinkableResourceType;
      resource_id: string;
      target_project_id: string;
      granted_actions: ResourceLinkAction[];
      pinned_version?: string | null;
    }) => http.post<ResourceLinkItem>("/resource-links", body),
    update: (
      linkId: string,
      body: { granted_actions?: ResourceLinkAction[]; pinned_version?: string | null },
    ) => http.patch<ResourceLinkItem>(`/resource-links/${segment(linkId)}`, body),
    revoke: (linkId: string) => http.delete<void>(`/resource-links/${segment(linkId)}`),
  };
}
