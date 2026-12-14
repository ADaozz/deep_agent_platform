/** Typed API client & SSE PresentationEvent stream consumer with Last-Event-ID reconnect. */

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

export interface ProjectItem {
  project_id: string;
  tenant_id: string;
  workspace_id: string;
  name: string;
  description: string;
  archived?: boolean;
  pending_owner_reassignment?: boolean;
  my_role?: "project_owner" | "project_admin" | "editor" | "viewer" | null;
}

export interface ProjectMemberItem {
  project_id: string;
  principal_id: string;
  role: "project_owner" | "project_admin" | "editor" | "viewer";
  display_name?: string;
  email?: string;
}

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

export interface ModelItem {
  model_id: string;
  label: string;
  provider: string;
  description: string;
  supports_vision: boolean;
}

export interface LibraryFile {
  file_id: string;
  workspace_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  source: string;
  created_at: string;
}

export interface MemoryPolicyPayload {
  global_read: boolean;
  global_write: boolean;
  archive_recall: boolean;
  project_memory: boolean;
  base_library_search?: boolean;
}

export interface MemoryItem {
  memory_id: string;
  scope: "global" | "project";
  project_id: string | null;
  kind: "preference" | "fact" | "decision" | "constraint";
  memory_key: string;
  content: string;
  version: number;
  status: "active" | "superseded" | "expired" | "deleted" | "revoked";
  confidence: number;
  source_conversation_id: string | null;
  source_branch_id: string | null;
  source_archive_id: string | null;
  source_file_ids: string[];
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationItem {
  conversation_id: string;
  workspace_id: string;
  project_id?: string | null;
  title: string;
  default_branch_id: string;
  model_id: string;
  permission_mode: string;
  has_messages?: boolean;
  memory_policy?: MemoryPolicyPayload;
  updated_at?: string;
}

export interface MessageAttachment {
  file_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
}

export interface TokenUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  reasoning_tokens?: number;
}

export interface FileDiffLine {
  type: "context" | "add" | "del";
  old_line?: number | null;
  new_line?: number | null;
  text: string;
}

export interface FileDiffSummary {
  filename: string;
  added: number;
  removed: number;
  lines?: FileDiffLine[];
}

export interface RunTraceCommandItem {
  id: string;
  label: string;
  status: "running" | "done" | "error";
  duration_ms?: number | null;
}

export interface MessageItem {
  references?: Record<string, string>;
  node_id: string;
  branch_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  run_id: string | null;
  attachments: MessageAttachment[];
  created_at: string;
  duration_ms?: number | null;
  usage?: TokenUsage | null;
}

export interface PendingToolCall {
  tool_call_id: string;
  name: string;
  description: string;
  risk_level?: "standard" | "high";
}

export interface AttentionItem {
  item_id: string;
  kind: "approval" | "human_input" | "run_failed" | "connector_auth";
  summary: string;
  tenant_id?: string;
  conversation_id?: string;
  conversation_title?: string;
  branch_id?: string;
  branch_name?: string;
  run_id?: string;
  installation_id?: string;
  workflow_id?: string;
  workflow_run_id?: string;
  dismissible: boolean;
  updated_at: string;
}

export async function fetchAttention(session: AuthSession): Promise<AttentionItem[]> {
  return jsonRequest<AttentionItem[]>(`${API_BASE}/attention`, { headers: authHeaders(session) });
}

export async function dismissAttention(session: AuthSession, itemId: string): Promise<void> {
  await jsonRequest<void>(`${API_BASE}/attention/${encodeURIComponent(itemId)}/dismiss`, {
    method: "POST",
    headers: authHeaders(session),
  });
}

export interface HumanInputOption {
  value: string;
  label: string;
  description?: string;
  allowsCustomText?: boolean;
}

export interface HumanInputField {
  id: string;
  type: "text" | "textarea" | "single_select" | "multi_select" | "boolean" | "secret";
  label: string;
  required?: boolean;
  placeholder?: string;
  options?: HumanInputOption[];
  secret_name?: string;
  secret_scope?: "host" | "sandbox";
}

export interface HumanInputPrompt {
  type?: string;
  title?: string;
  reason?: string;
  question?: string;
  interactionType?: string;
  fields?: HumanInputField[];
  impact?: string[];
  recommendation?: { value: string; reason?: string };
  interactionId?: string;
  [key: string]: unknown;
}

export interface PendingInteraction {
  kind: "human_input";
  prompt?: HumanInputPrompt;
}

export interface RunItem {
  run_id: string;
  conversation_id: string;
  branch_id: string;
  status: string;
  model_id: string;
  permission_mode: string;
  reasoning_effort?: string;
  prompt_text: string;
  output_text: string;
  error_message: string | null;
  pending_interaction: PendingInteraction | null;
  created_at: string;
  updated_at: string;
}

export interface ArtifactItem {
  artifact_id: string;
  conversation_id: string;
  branch_id: string;
  run_id: string;
  filename: string;
  content_type: string;
  latest_version: number;
  updated_at?: string;
}

export interface ArtifactDetail extends ArtifactItem {
  versions: Array<{
    version_id: string;
    version_number: number;
    size_bytes: number;
    has_preview: boolean;
    preview_content_type: string | null;
    created_at: string;
  }>;
}

export interface PresentationEventEnvelope {
  event_id: string;
  sequence: number;
  schema_version: string;
  tenant_id: string;
  conversation_id: string;
  branch_id: string;
  run_id: string;
  event_type:
    | "MessageDelta"
    | "ThinkingDelta"
    | "ActivitySummaryUpdated"
    | "ArtifactAvailable"
    | "ApprovalRequired"
    | "HumanInputRequired"
    | "RunStateChanged"
    | "RunCompleted";
  payload: Record<string, unknown>;
  timestamp: string;
}

const API_BASE = "/api/v1";

function authHeaders(session: Pick<AuthSession, "token" | "tenantId">): HeadersInit {
  return {
    Authorization: `Bearer ${session.token}`,
    "X-Tenant-Id": session.tenantId,
  };
}

export const TENANT_ACCESS_REVOKED_EVENT = "dap:tenant-access-revoked";

function extractApiErrorMessage(raw: string, status: number): string {
  const trimmed = raw.trim();
  if (!trimmed) return `请求失败 (${status})`;
  if (trimmed.startsWith("{")) {
    try {
      const parsed = JSON.parse(trimmed) as { detail?: unknown; message?: unknown; error?: unknown };
      const detail = parsed.detail ?? parsed.message ?? parsed.error;
      if (typeof detail === "string" && detail.trim()) {
        return detail.trim();
      }
    } catch {
      // Fall back to raw text when not valid JSON.
    }
  }
  return trimmed;
}

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const body = await resp.text().catch(() => "");
    const message = extractApiErrorMessage(body, resp.status);
    if (
      resp.status === 403 &&
      typeof window !== "undefined" &&
      /is not a member of tenant|tenant .* not found/i.test(message)
    ) {
      let tenantId: string | null = null;
      const hdrs = init?.headers;
      if (hdrs instanceof Headers) {
        tenantId = hdrs.get("X-Tenant-Id");
      } else if (hdrs && !Array.isArray(hdrs)) {
        tenantId = (hdrs as Record<string, string>)["X-Tenant-Id"] ?? null;
      }
      window.dispatchEvent(new CustomEvent(TENANT_ACCESS_REVOKED_EVENT, { detail: { tenantId } }));
      throw new Error("当前工作空间已变更或权限已失效，正在切换回可用空间…");
    }
    throw new Error(message);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

export async function bootstrapDevSession(email = "dev@deep-agent.local", displayName = "Workspace User"): Promise<AuthSession> {
  const tokRes = await jsonRequest<{ access_token: string }>(`${API_BASE}/auth/dev-token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, display_name: displayName }),
  });
  const token = tokRes.access_token;
  const me = await jsonRequest<{
    principal_id: string;
    email: string;
    display_name: string;
    memberships: Array<{
      tenant_id: string;
      role: string;
      tenant_name?: string;
      tenant_slug?: string;
      is_personal?: boolean;
      workspace_id?: string;
    }>;
  }>(`${API_BASE}/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  let spaces: TenantSpace[] = me.memberships.map((m) => ({
    tenant_id: m.tenant_id,
    role: m.role,
    tenant_name: m.tenant_name || m.tenant_id,
    tenant_slug: m.tenant_slug || "",
    workspace_id: m.workspace_id || "",
    is_personal: Boolean(m.is_personal),
  }));

  let activeSpace = spaces[0];
  if (typeof window !== "undefined" && spaces.length > 0) {
    const savedTid = window.localStorage.getItem("dap.activeSpaceId");
    const matched = spaces.find((s) => s.tenant_id === savedTid);
    if (matched) activeSpace = matched;
  }

  let tenantId = activeSpace?.tenant_id;
  let workspaceId = activeSpace?.workspace_id || "";
  let tenantName = activeSpace?.tenant_name || "个人空间";
  let role = activeSpace?.role || "org_owner";

  if (!tenantId) {
    const slug = `ws-${me.principal_id.slice(-8).toLowerCase()}`;
    const created = await jsonRequest<{ tenant_id: string; name: string; slug: string; personal_workspace_id: string }>(`${API_BASE}/tenants`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ name: `${me.display_name} Workspace`, slug }),
    });
    tenantId = created.tenant_id;
    workspaceId = created.personal_workspace_id;
    tenantName = created.name;
    role = "org_owner";
    spaces = [{ tenant_id: tenantId, role, tenant_name: tenantName, tenant_slug: created.slug, workspace_id: workspaceId, is_personal: true }];
  } else if (!workspaceId) {
    const workspaces = await jsonRequest<Array<{ workspace_id: string; kind: string }>>(`${API_BASE}/workspaces`, {
      headers: { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenantId },
    });
    workspaceId = workspaces.find((w) => w.kind === "personal")?.workspace_id ?? workspaces[0]?.workspace_id ?? "";
    spaces = spaces.map((s) => (s.tenant_id === tenantId ? { ...s, workspace_id: workspaceId } : s));
  }

  return {
    token,
    principalId: me.principal_id,
    email: me.email,
    displayName: me.display_name,
    tenantId,
    workspaceId,
    tenantName,
    role,
    spaces,
  };
}

export async function createTenantSpace(session: AuthSession, name: string): Promise<TenantSpace> {
  const slug = `org-${Math.random().toString(36).slice(2, 10)}`;
  const created = await jsonRequest<{ tenant_id: string; name: string; slug: string; personal_workspace_id: string }>(`${API_BASE}/tenants`, {
    method: "POST",
    headers: { Authorization: `Bearer ${session.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ name: name.trim(), slug }),
  });
  return {
    tenant_id: created.tenant_id,
    role: "org_owner",
    tenant_name: created.name,
    tenant_slug: created.slug,
    workspace_id: created.personal_workspace_id,
    is_personal: false,
  };
}

export function fetchProjects(session: AuthSession, includeArchived = false): Promise<ProjectItem[]> {
  const qs = new URLSearchParams();
  if (includeArchived) qs.set("include_archived", "true");
  const suffix = qs.toString() ? `?${qs}` : "";
  return jsonRequest<ProjectItem[]>(`${API_BASE}/projects${suffix}`, { headers: authHeaders(session) });
}

export function createProject(session: AuthSession, name: string): Promise<ProjectItem> {
  return jsonRequest<ProjectItem>(`${API_BASE}/projects`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ workspace_id: session.workspaceId, name: name.trim(), description: "" }),
  });
}

export function updateProject(
  session: AuthSession,
  projectId: string,
  body: { name?: string; description?: string; archived?: boolean },
): Promise<ProjectItem> {
  return jsonRequest<ProjectItem>(`${API_BASE}/projects/${projectId}`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchProjectFiles(session: AuthSession, projectId: string): Promise<LibraryFile[]> {
  return jsonRequest<LibraryFile[]>(`${API_BASE}/projects/${projectId}/files`, { headers: authHeaders(session) });
}

export async function attachProjectFile(session: AuthSession, projectId: string, fileId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/projects/${projectId}/files/${fileId}`, {
    method: "PUT",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export async function detachProjectFile(session: AuthSession, projectId: string, fileId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/projects/${projectId}/files/${fileId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function fetchProjectMembers(session: AuthSession, projectId: string): Promise<ProjectMemberItem[]> {
  return jsonRequest<ProjectMemberItem[]>(`${API_BASE}/projects/${projectId}/members`, { headers: authHeaders(session) });
}

export function addProjectMember(
  session: AuthSession,
  projectId: string,
  principalId: string,
  role: ProjectMemberItem["role"] = "editor",
): Promise<ProjectMemberItem> {
  return jsonRequest<ProjectMemberItem>(`${API_BASE}/projects/${projectId}/members`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ principal_id: principalId, role }),
  });
}

export function updateProjectMemberRole(
  session: AuthSession,
  projectId: string,
  principalId: string,
  role: ProjectMemberItem["role"],
): Promise<ProjectMemberItem> {
  return jsonRequest<ProjectMemberItem>(`${API_BASE}/projects/${projectId}/members/${encodeURIComponent(principalId)}`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
}

export function transferProjectOwnership(
  session: AuthSession,
  projectId: string,
  targetPrincipalId: string,
  keepFormerAsAdmin = true,
): Promise<{
  project_id: string;
  new_owner_principal_id: string;
  new_owner_role: string;
  former_owner_principal_id: string;
  former_owner_role: string;
}> {
  return jsonRequest(`${API_BASE}/projects/${projectId}/transfer-ownership`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({
      target_principal_id: targetPrincipalId,
      keep_former_as_admin: keepFormerAsAdmin,
    }),
  });
}

export async function deleteProject(session: AuthSession, projectId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/projects/${projectId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export async function removeProjectMember(session: AuthSession, projectId: string, principalId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/projects/${projectId}/members/${principalId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function fetchEffectiveAuthz(session: AuthSession, projectId?: string | null): Promise<EffectiveAuthz> {
  const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  return jsonRequest<EffectiveAuthz>(`${API_BASE}/authz/effective${qs}`, { headers: authHeaders(session) });
}

export function fetchOrgPolicy(
  session: AuthSession,
): Promise<{ policy: SecurityPolicyItem; effective: EffectiveSecurityPolicy }> {
  return jsonRequest(`${API_BASE}/policies/org`, { headers: authHeaders(session) });
}

export function updateOrgPolicy(
  session: AuthSession,
  body: Partial<{
    allow_member_project_creation: boolean;
    allow_personal_connectors: boolean;
    allow_stdio_mcp: boolean;
    allowed_model_ids: string[] | null;
    blocked_tool_patterns: string[];
    blocked_connector_targets: string[];
    max_workflow_loop_iterations: number;
  }>,
): Promise<{ policy: SecurityPolicyItem; effective: EffectiveSecurityPolicy }> {
  return jsonRequest(`${API_BASE}/policies/org`, {
    method: "PUT",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function fetchProjectPolicy(
  session: AuthSession,
  projectId: string,
): Promise<{
  org_policy: SecurityPolicyItem;
  project_policy: SecurityPolicyItem | null;
  effective: EffectiveSecurityPolicy;
}> {
  return jsonRequest(`${API_BASE}/policies/projects/${encodeURIComponent(projectId)}`, {
    headers: authHeaders(session),
  });
}

export function updateProjectPolicy(
  session: AuthSession,
  projectId: string,
  body: Partial<{
    allow_personal_connectors: boolean | null;
    allow_stdio_mcp: boolean | null;
    allowed_model_ids: string[] | null;
    blocked_tool_patterns: string[];
    blocked_connector_targets: string[];
    max_workflow_loop_iterations: number | null;
  }>,
): Promise<{
  org_policy: SecurityPolicyItem;
  project_policy: SecurityPolicyItem;
  effective: EffectiveSecurityPolicy;
}> {
  return jsonRequest(`${API_BASE}/policies/projects/${encodeURIComponent(projectId)}`, {
    method: "PUT",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function addTenantMember(
  session: AuthSession,
  principalIdOrEmail: string,
  role: "org_owner" | "org_admin" | "member" = "member",
): Promise<{ tenant_id: string; principal_id: string; role: string; personal_workspace_id: string }> {
  const clean = principalIdOrEmail.trim();
  const payload = clean.includes("@")
    ? { email: clean, role }
    : { principal_id: clean, role };
  return jsonRequest(`${API_BASE}/tenants/members`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateTenantMemberRole(
  session: AuthSession,
  principalId: string,
  role: "org_owner" | "org_admin" | "member",
): Promise<{ tenant_id: string; principal_id: string; role: string }> {
  return jsonRequest(`${API_BASE}/tenants/members/${encodeURIComponent(principalId)}`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
}

export async function removeTenantMember(
  session: AuthSession,
  principalId: string,
  reassignProjectsTo?: string,
): Promise<void> {
  const qs = reassignProjectsTo
    ? `?reassign_projects_to=${encodeURIComponent(reassignProjectsTo)}`
    : "";
  const res = await fetch(`${API_BASE}/tenants/members/${encodeURIComponent(principalId)}${qs}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function transferOrgOwnership(
  session: AuthSession,
  targetPrincipalId: string,
  keepFormerAsAdmin = true,
): Promise<{
  tenant_id: string;
  new_owner_principal_id: string;
  new_owner_role: string;
  former_owner_principal_id: string;
  former_owner_role: string;
}> {
  return jsonRequest(`${API_BASE}/tenants/transfer-ownership`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({
      target_principal_id: targetPrincipalId,
      keep_former_as_admin: keepFormerAsAdmin,
    }),
  });
}

export async function deleteCurrentTenant(session: AuthSession): Promise<void> {
  const res = await fetch(`${API_BASE}/tenants/current`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function fetchGovernanceProjectDirectory(
  session: AuthSession,
  includeArchived = true,
): Promise<GovernanceProjectDirectoryItem[]> {
  const qs = includeArchived ? "?include_archived=true" : "?include_archived=false";
  return jsonRequest<GovernanceProjectDirectoryItem[]>(`${API_BASE}/tenants/projects/directory${qs}`, {
    headers: authHeaders(session),
  });
}

export function governanceArchiveProject(
  session: AuthSession,
  projectId: string,
  archived = true,
): Promise<{ project_id: string; archived: boolean; pending_owner_reassignment: boolean }> {
  return jsonRequest(`${API_BASE}/projects/${encodeURIComponent(projectId)}/governance/archive`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ archived }),
  });
}

export function governanceReassignProjectOwner(
  session: AuthSession,
  projectId: string,
  newOwnerPrincipalId: string,
): Promise<{ project_id: string; principal_id: string; role: string }> {
  return jsonRequest(`${API_BASE}/projects/${encodeURIComponent(projectId)}/governance/reassign-owner`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ new_owner_principal_id: newOwnerPrincipalId }),
  });
}

export function resourceLinksApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/resource-links`;
  return {
    list: (params?: {
      resource_type?: LinkableResourceType;
      resource_id?: string;
      target_project_id?: string;
    }) => {
      const qs = new URLSearchParams();
      if (params?.resource_type) qs.set("resource_type", params.resource_type);
      if (params?.resource_id) qs.set("resource_id", params.resource_id);
      if (params?.target_project_id) qs.set("target_project_id", params.target_project_id);
      const suffix = qs.toString() ? `?${qs}` : "";
      return jsonRequest<ResourceLinkItem[]>(`${root}${suffix}`, { headers });
    },
    create: (body: {
      resource_type: LinkableResourceType;
      resource_id: string;
      target_project_id: string;
      granted_actions: ResourceLinkAction[];
      pinned_version?: string | null;
    }) =>
      jsonRequest<ResourceLinkItem>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    update: (
      linkId: string,
      body: { granted_actions?: ResourceLinkAction[]; pinned_version?: string | null },
    ) =>
      jsonRequest<ResourceLinkItem>(`${root}/${encodeURIComponent(linkId)}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    revoke: (linkId: string) =>
      jsonRequest<void>(`${root}/${encodeURIComponent(linkId)}`, { method: "DELETE", headers }),
  };
}

export function fetchProjectKnowledgeSpaces(session: AuthSession, projectId: string): Promise<Array<{ space_id: string; name: string; visibility?: string }>> {
  return jsonRequest(`${API_BASE}/knowledge/projects/${projectId}/spaces`, { headers: authHeaders(session) });
}

export async function bindProjectKnowledgeSpace(session: AuthSession, projectId: string, spaceId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/knowledge/projects/${projectId}/spaces/${spaceId}`, {
    method: "PUT",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export async function unbindProjectKnowledgeSpace(session: AuthSession, projectId: string, spaceId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/knowledge/projects/${projectId}/spaces/${spaceId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function fetchModels(session: AuthSession): Promise<ModelItem[]> {
  return jsonRequest<ModelItem[]>(`${API_BASE}/models`, { headers: authHeaders(session) });
}

export function fetchConversations(session: AuthSession): Promise<ConversationItem[]> {
  const qs = new URLSearchParams({ workspace_id: session.workspaceId });
  return jsonRequest<ConversationItem[]>(`${API_BASE}/conversations?${qs}`, { headers: authHeaders(session) });
}

export function createConversation(
  session: AuthSession,
  params: { title?: string; model_id?: string; permission_mode?: string; project_id?: string | null; memory_policy?: MemoryPolicyPayload },
): Promise<ConversationItem> {
  return jsonRequest<ConversationItem>(`${API_BASE}/conversations`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({
      workspace_id: session.workspaceId,
      title: params.title ?? "New Conversation",
      model_id: params.model_id ?? "default",
      permission_mode: "allow",
      ...(params.project_id ? { project_id: params.project_id } : {}),
      ...(params.memory_policy ? { memory_policy: params.memory_policy } : {}),
    }),
  });
}

export function updateConversation(
  session: AuthSession,
  conversationId: string,
  patch: { title?: string; project_id?: string | null; status?: "active" | "archived" },
): Promise<ConversationItem> {
  return jsonRequest<ConversationItem>(`${API_BASE}/conversations/${conversationId}`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

export async function deleteConversation(session: AuthSession, conversationId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/conversations/${conversationId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
  if (!res.ok) throw new Error(await res.text());
}

export function updateConversationMemoryPolicy(
  session: AuthSession,
  conversationId: string,
  policy: MemoryPolicyPayload,
): Promise<{ conversation_id: string; memory_policy: MemoryPolicyPayload }> {
  return jsonRequest(`${API_BASE}/conversations/${conversationId}/memory-policy`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({
      global_read: policy.global_read,
      global_write: policy.global_write,
      archive_recall: policy.archive_recall,
      project_memory: policy.project_memory,
    }),
  });
}

export function fetchMessages(session: AuthSession, branchId: string): Promise<MessageItem[]> {
  return jsonRequest<MessageItem[]>(`${API_BASE}/branches/${branchId}/messages`, { headers: authHeaders(session) });
}

export function fetchBranchRuns(session: AuthSession, branchId: string): Promise<RunItem[]> {
  return jsonRequest<RunItem[]>(`${API_BASE}/branches/${branchId}/runs`, { headers: authHeaders(session) });
}

export function startRun(
  session: AuthSession,
  branchId: string,
  body: {
    prompt: string;
    attachment_ids: string[];
    knowledge_space_id?: string;
    model_id?: string;
    permission_mode?: string;
    reasoning_effort?: string;
  },
): Promise<RunItem> {
  return jsonRequest<RunItem>(`${API_BASE}/branches/${branchId}/runs`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function sendRunCommand(
  session: AuthSession,
  runId: string,
  command_type: string,
  payload: Record<string, unknown> = {},
): Promise<{ command_id: string; status: string }> {
  const idempotency_key = `${command_type}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return jsonRequest(`${API_BASE}/runs/${runId}/commands`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ command_type, idempotency_key, payload }),
  });
}

/** Submit structured input; secret fields travel separately and are never written to run commands. */
export function submitHumanInput(
  session: AuthSession,
  runId: string,
  values: Record<string, unknown>,
  secrets?: Record<string, string>,
): Promise<{ run_id: string; status: string }> {
  return jsonRequest(`${API_BASE}/runs/${runId}/human-input`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ values, ...(secrets && Object.keys(secrets).length ? { secrets } : {}) }),
  });
}

export async function uploadLibraryFile(session: AuthSession, file: File, signal?: AbortSignal): Promise<LibraryFile> {
  const form = new FormData();
  form.append("workspace_id", session.workspaceId);
  form.append("file", file);
  return jsonRequest<LibraryFile>(`${API_BASE}/files/uploads`, {
    method: "POST",
    headers: authHeaders(session),
    body: form,
    signal,
  });
}

export function fetchLibraryFiles(session: AuthSession, query = ""): Promise<LibraryFile[]> {
  const qs = new URLSearchParams({ workspace_id: session.workspaceId });
  if (query.trim()) qs.set("q", query.trim());
  return jsonRequest<LibraryFile[]>(`${API_BASE}/files?${qs}`, { headers: authHeaders(session) });
}

export function deleteLibraryFile(session: AuthSession, fileId: string): Promise<void> {
  return jsonRequest<void>(`${API_BASE}/files/${fileId}`, {
    method: "DELETE",
    headers: authHeaders(session),
  });
}

export interface FileChunkPreview {
  file_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  can_render_pdf: boolean;
  can_render_image: boolean;
  chunks: Array<{ ordinal: number; location: string; text: string }>;
}

export function fetchFileChunks(session: AuthSession, fileId: string): Promise<FileChunkPreview> {
  return jsonRequest<FileChunkPreview>(`${API_BASE}/files/${fileId}/chunks`, { headers: authHeaders(session) });
}

export interface SpreadsheetPreview {
  file_id: string;
  filename: string;
  sheets: Array<{ name: string; rows: string[][] }>;
}

export function fetchSpreadsheetPreview(session: AuthSession, fileId: string): Promise<SpreadsheetPreview> {
  return jsonRequest<SpreadsheetPreview>(`${API_BASE}/files/${fileId}/spreadsheet`, { headers: authHeaders(session) });
}

export function fetchArtifacts(session: AuthSession, conversationId: string): Promise<ArtifactItem[]> {
  const qs = new URLSearchParams({ conversation_id: conversationId });
  return jsonRequest<ArtifactItem[]>(`${API_BASE}/artifacts?${qs}`, { headers: authHeaders(session) });
}

export function fetchArtifactDetail(session: AuthSession, artifactId: string): Promise<ArtifactDetail> {
  return jsonRequest<ArtifactDetail>(`${API_BASE}/artifacts/${artifactId}`, { headers: authHeaders(session) });
}

export function fetchAuthorizedBlob(session: AuthSession, url: string): Promise<{ blob: Blob; contentType: string }> {
  return fetch(url, { headers: authHeaders(session) }).then(async (resp) => {
    if (!resp.ok) {
      throw new Error(`Failed to fetch content (${resp.status})`);
    }
    const contentType = resp.headers.get("content-type") || "application/octet-stream";
    return { blob: await resp.blob(), contentType };
  });
}

export interface SearchSourceRef {
  id: string;
  kind: "file" | "web";
  title: string;
  url?: string;
  file_id?: string | null;
  version_id?: string | null;
  location?: string | null;
  snippet?: string | null;
  favicon?: string | null;
}

export interface RunTraceStep {
  kind: "step";
  step_id?: string;
  tool_name?: string;
  sequence: number;
  summary: string;
  phase: string;
  active: boolean;
  duration_ms?: number | null;
  file_diffs?: FileDiffSummary[];
  commands?: RunTraceCommandItem[];
}

export interface RunTraceSearch {
  kind: "search";
  sequence: number;
  search_id: string;
  search_kind: "file" | "web";
  status: "searching" | "done" | "error" | "cancelled";
  summary: string;
  phase: string;
  source_refs: SearchSourceRef[];
  source_count: number;
  active: boolean;
  duration_ms?: number | null;
}

export interface RunTraceThinking {
  kind: "thinking";
  round: number;
  sequence: number;
  text: string;
  active: boolean;
  duration_ms?: number | null;
}

export type RunTraceItem = RunTraceStep | RunTraceThinking | RunTraceSearch;

function mergeSearchSources(existing: SearchSourceRef[], incoming: SearchSourceRef[]): SearchSourceRef[] {
  const seen = new Set<string>();
  const out: SearchSourceRef[] = [];
  for (const ref of [...existing, ...incoming]) {
    if (!ref?.id || seen.has(ref.id)) continue;
    seen.add(ref.id);
    out.push(ref);
    if (out.length >= 20) break;
  }
  return out;
}

/** Apply a single live PresentationEvent to the chronological RunTrace timeline. */
export function applyPresentationEventToTrace(
  items: RunTraceItem[],
  evt: PresentationEventEnvelope,
): RunTraceItem[] {
  if (evt.event_type === "ThinkingDelta") {
    const round = Number(evt.payload.round ?? 1) || 1;
    const text = String(evt.payload.text ?? "");
    const didReset = Boolean(evt.payload.reset);
    const done = Boolean(evt.payload.done);
    const rawDur = evt.payload.duration_ms;
    const durationMs = typeof rawDur === "number" && Number.isFinite(rawDur) && rawDur >= 0 ? rawDur : undefined;
    const idx = items.findIndex((item) => item.kind === "thinking" && item.round === round);
    if (idx === -1) {
      if (!text && !didReset) return items;
      const created: RunTraceThinking = {
        kind: "thinking",
        round,
        sequence: evt.sequence,
        text,
        active: !done,
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      };
      return [...items, created].slice(-60);
    }
    const existing = items[idx] as RunTraceThinking;
    const nextText = didReset ? text : existing.text + text;
    const nextActive = done ? false : text ? true : existing.active;
    const nextDur = durationMs ?? existing.duration_ms;
    if (nextText === existing.text && nextActive === existing.active && nextDur === existing.duration_ms) return items;
    const copy = items.slice();
    copy[idx] = { ...existing, text: nextText, active: nextActive, ...(nextDur !== undefined ? { duration_ms: nextDur } : {}) };
    return copy;
  }

  if (evt.event_type === "ActivitySummaryUpdated") {
    const summary = String(evt.payload.summary ?? "").trim();
    if (!summary) return items;
    const phase = String(evt.payload.phase ?? "");
    const active = Boolean(evt.payload.active);
    const rawDur = evt.payload.duration_ms;
    const durationMs = typeof rawDur === "number" && Number.isFinite(rawDur) && rawDur >= 0 ? rawDur : undefined;
    const searchId = String(evt.payload.search_id ?? "").trim();
    if (searchId) {
      const searchKind: "file" | "web" = evt.payload.search_kind === "web" ? "web" : "file";
      const rawStatus = String(evt.payload.status ?? (active ? "searching" : "done"));
      const status: RunTraceSearch["status"] =
        rawStatus === "searching" || rawStatus === "error" || rawStatus === "cancelled" ? rawStatus : "done";
      const incomingRefs = Array.isArray(evt.payload.source_refs)
        ? (evt.payload.source_refs as SearchSourceRef[])
        : [];
      const sourceCount = Number(evt.payload.source_count ?? incomingRefs.length) || incomingRefs.length;
      const copy = items.map((item) => ({ ...item }));
      const idx = copy.findIndex((item) => item.kind === "search" && item.search_id === searchId);
      if (idx !== -1) {
        const prev = copy[idx] as RunTraceSearch;
        const merged = mergeSearchSources(prev.source_refs ?? [], incomingRefs);
        copy[idx] = {
          ...prev,
          summary,
          status,
          active,
          source_refs: merged,
          source_count: Math.max(sourceCount, merged.length),
          ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
        };
        return copy;
      }
      copy.push({
        kind: "search",
        sequence: evt.sequence,
        search_id: searchId,
        search_kind: searchKind,
        status,
        summary,
        phase: phase || "searching",
        source_refs: incomingRefs,
        source_count: Math.max(sourceCount, incomingRefs.length),
        active,
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      });
      return copy.slice(-60);
    }
    const copy = items.map((item) => ({ ...item }));
    const stepId = String(evt.payload.step_id ?? "").trim();
    const toolName = String(evt.payload.tool_name ?? "").trim() || undefined;
    const fileDiffs = Array.isArray(evt.payload.file_diffs)
      ? (evt.payload.file_diffs as FileDiffSummary[])
      : undefined;
    const commands = Array.isArray(evt.payload.commands)
      ? (evt.payload.commands as RunTraceCommandItem[])
      : undefined;

    if (stepId) {
      const idx = copy.findIndex((item) => item.kind === "step" && item.step_id === stepId);
      if (idx !== -1) {
        const prev = copy[idx] as RunTraceStep;
        copy[idx] = {
          ...prev,
          summary,
          phase: phase || prev.phase,
          active,
          ...(fileDiffs !== undefined ? { file_diffs: fileDiffs } : {}),
          ...(commands !== undefined ? { commands } : {}),
          ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
        };
        return copy;
      }
      copy.push({
        kind: "step",
        step_id: stepId,
        tool_name: toolName,
        sequence: evt.sequence,
        summary,
        phase,
        active,
        ...(fileDiffs ? { file_diffs: fileDiffs } : {}),
        ...(commands ? { commands } : {}),
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      });
      return copy.slice(-60);
    }

    if (!active) {
      for (let i = copy.length - 1; i >= 0; i -= 1) {
        const prev = copy[i];
        if (prev.kind === "step" && !prev.step_id && prev.phase === phase && prev.active) {
          prev.summary = summary;
          prev.active = false;
          if (fileDiffs) prev.file_diffs = fileDiffs;
          return copy;
        }
      }
    }
    const tail = copy.at(-1);
    if (tail && tail.kind === "step" && !tail.step_id && tail.summary === summary) {
      tail.active = active;
      return copy;
    }
    copy.push({
      kind: "step",
      sequence: evt.sequence,
      summary,
      phase,
      active,
      ...(fileDiffs ? { file_diffs: fileDiffs } : {}),
    });
    return copy.slice(-60);
  }

  return items;
}

export interface RunTraceDetail {
  run_id: string;
  status: string;
  duration_ms?: number | null;
  usage?: TokenUsage | null;
  items: RunTraceItem[];
}

/** Fetch chronological Level-1 trace items + elapsed duration & usage without MessageDeltas. */
export async function fetchRunTraceDetail(session: AuthSession, runId: string): Promise<RunTraceDetail> {
  const data = await jsonRequest<Partial<RunTraceDetail>>(`${API_BASE}/runs/${runId}/trace`, {
    headers: authHeaders(session),
  });
  return {
    run_id: data.run_id ?? runId,
    status: data.status ?? "COMPLETED",
    duration_ms: typeof data.duration_ms === "number" ? data.duration_ms : null,
    usage: data.usage ?? null,
    items: Array.isArray(data.items) ? data.items : [],
  };
}

/** Fetch chronological Level-1 trace items (steps + collapsible thinking) without MessageDeltas. */
export async function fetchRunTrace(session: AuthSession, runId: string): Promise<RunTraceItem[]> {
  const detail = await fetchRunTraceDetail(session, runId);
  return detail.items;
}

/** Stream SSE PresentationEvents using fetch with automatic Last-Event-ID reconnect & sequence dedup. */
export async function streamRunPresentationEvents(
  session: AuthSession,
  runId: string,
  onEvent: (event: PresentationEventEnvelope) => void,
  signal: AbortSignal,
  initialAfterSequence = 0,
): Promise<void> {
  let lastSequence = initialAfterSequence;
  const maxRetries = 4;

  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    if (signal.aborted) return;
    try {
      const resp = await fetch(`${API_BASE}/runs/${runId}/events?after_sequence=${lastSequence}`, {
        headers: {
          ...authHeaders(session),
          Accept: "text/event-stream",
          ...(lastSequence > 0 ? { "Last-Event-ID": String(lastSequence) } : {}),
        },
        signal,
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`SSE HTTP ${resp.status}`);
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let reachedTerminal = false;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const blocks = buffer.split("\n\n");
        buffer = blocks.pop() ?? "";
        for (const block of blocks) {
          if (!block.trim() || block.startsWith(":")) continue;
          const dataLines = block
            .split("\n")
            .filter((l) => l.startsWith("data:"))
            .map((l) => l.slice(5).trim());
          if (!dataLines.length) continue;
          const evt = JSON.parse(dataLines.join("\n")) as PresentationEventEnvelope;
          if (evt.sequence <= lastSequence) continue;
          lastSequence = evt.sequence;
          onEvent(evt);
          if (
            evt.event_type === "RunCompleted" ||
            evt.event_type === "ApprovalRequired" ||
            evt.event_type === "HumanInputRequired"
          ) {
            reachedTerminal = true;
          }
        }
      }
      if (reachedTerminal) return;
      // The server closes cleanly when the run is waiting for HITL or paused. If we reconnected
      // immediately after submitting a decision, the worker may not have left WAITING_APPROVAL
      // yet; retry from the last seen sequence instead of leaving the UI stuck.
      if (attempt === maxRetries) return;
      await new Promise((r) => setTimeout(r, 400 * (attempt + 1)));
    } catch (err) {
      if (signal.aborted) return;
      if (attempt === maxRetries) throw err;
      await new Promise((r) => setTimeout(r, 400 * (attempt + 1)));
    }
  }
}

export interface BranchItem {
  archived: boolean;
  branch_id: string;
  name: string;
  parent_branch_id: string | null;
  fork_from_node_id: string | null;
  head_node_id: string | null;
  is_default: boolean;
}

export async function fetchBranches(session: AuthSession, conversationId: string) {
  const detail = await jsonRequest<{ branches: BranchItem[] }>(
    `${API_BASE}/conversations/${conversationId}`, { headers: authHeaders(session) },
  );
  return detail.branches;
}

export function forkBranch(session: AuthSession, branchId: string, nodeId: string, name: string) {
  return jsonRequest<{ branch_id: string; name: string }>(`${API_BASE}/branches/${branchId}/forks`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ node_id: nodeId, name }),
  });
}

export function updateBranch(session: AuthSession, branchId: string, changes: { name?: string; archived?: boolean }) {
  return jsonRequest<Pick<BranchItem, "branch_id" | "name" | "archived">>(`${API_BASE}/branches/${branchId}`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  });
}

interface BranchHead {
  branch_id: string;
  name: string;
  content: string;
  files: string[];
}

export interface BranchComparison {
  target: BranchHead;
  sources: BranchHead[];
  conflicts: string[];
  revision: { target_head: string; sources: Record<string, string> };
}

export function prepareReferences(session: AuthSession, target: string, branches: string[]) {
  return jsonRequest<BranchComparison>(`${API_BASE}/branches/${target}/references/prepare`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ branches }),
  });
}

export function commitReferences(session: AuthSession, target: string, revision: BranchComparison["revision"]) {
  return jsonRequest<{ node_id: string }>(`${API_BASE}/branches/${target}/references/commit`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(revision),
  });
}

export interface GraphMessage {
  node_id: string;
  parent_node_id: string | null;
  branch_id: string;
  role: MessageItem["role"];
  references: Record<string, string>;
  preview: string;
}

export function fetchGraph(session: AuthSession, conversation: string) {
  return jsonRequest<GraphMessage[]>(`${API_BASE}/conversations/${conversation}/graph`, { headers: authHeaders(session) });
}

export interface KnowledgeSpace {
  space_id: string;
  name: string;
  visibility?: "personal" | "project" | "tenant";
  project_id?: string | null;
}
interface IndexedDocument {
  file_id: string;
  filename: string;
  indexed: boolean;
  state: "pending" | "parsing" | "ready" | "unsupported" | "unreadable" | "interrupted";
  chunks: number;
}
interface Evidence {
  source_id: string; file_id: string; version_id: string;
  filename: string; location: string; text: string;
}
interface KnowledgeAnswer { generated?: boolean; answer: string; citations: Evidence[]; skipped: string[] }

export function memoryApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = API_BASE + "/memories";
  return {
    list: (q = "") => {
      const qs = new URLSearchParams();
      if (q.trim()) qs.set("q", q.trim());
      const suffix = qs.toString() ? `?${qs}` : "";
      return jsonRequest<MemoryItem[]>(`${root}${suffix}`, { headers });
    },
    upsert: (body: {
      scope?: "global" | "project";
      kind: MemoryItem["kind"];
      memory_key: string;
      content: string;
      project_id?: string | null;
    }) =>
      jsonRequest<MemoryItem & { outcome: string }>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    edit: (memoryId: string, content: string) =>
      jsonRequest<MemoryItem>(`${root}/${memoryId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ content }),
      }),
    remove: (memoryId: string) =>
      jsonRequest<void>(`${root}/${memoryId}`, {
        method: "DELETE",
        headers,
      }),
  };
}

export function knowledgeApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = API_BASE + "/knowledge";
  const post = <T,>(path: string, body: object) => jsonRequest<T>(root + path, {
    method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  return {
    sources: (run: string) => jsonRequest<(Evidence & { key: string })[]>(root + "/runs/" + run + "/sources", { headers }),
    spaces: () => jsonRequest<KnowledgeSpace[]>(`${root}/spaces`, { headers }),
    listSpaces: (projectId?: string | null) =>
      jsonRequest<KnowledgeSpace[]>(
        projectId ? `${root}/spaces?project_id=${encodeURIComponent(projectId)}` : `${root}/spaces`,
        { headers },
      ),
    create: (
      name: string,
      opts?: { visibility?: "personal" | "project" | "tenant"; project_id?: string | null },
    ) =>
      post<KnowledgeSpace>("/spaces", {
        name,
        ...(opts?.visibility ? { visibility: opts.visibility } : {}),
        ...(opts?.project_id ? { project_id: opts.project_id } : {}),
      }),
    documents: (id: string) => jsonRequest<IndexedDocument[]>(
      root + "/spaces/" + id + "/files", { headers }),
    retry: (id: string, file: string) => jsonRequest<unknown>(
      root + "/spaces/" + id + "/files/" + file + "/index", { method: "POST", headers }),
    include: (id: string, file: string) => jsonRequest<void>(
      root + "/spaces/" + id + "/files/" + file, { method: "PUT", headers }),
    remove: (id: string, file: string) => jsonRequest<void>(
      root + "/spaces/" + id + "/files/" + file, { method: "DELETE", headers }),
    upload: (id: string, file: File) => {
      const body = new FormData();
      body.append("workspace_id", session.workspaceId);
      body.append("file", file);
      return jsonRequest(root + "/spaces/" + id + "/uploads", { method: "POST", headers, body });
    },
    ask: (space_id: string, question: string) => post<KnowledgeAnswer>("/ask", { space_id, question }),
    download: async (hit: Evidence) => {
      const response = await fetch(API_BASE + "/files/" + hit.file_id + "/content", { headers });
      if (!response.ok) throw new Error("Source unavailable");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = hit.filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    },
  };
}

// ---------------------------------------------------------------------------
// Capability Center APIs (Models, Credentials, Skills, Connectors)
// ---------------------------------------------------------------------------

export interface ModelConfigItem {
  config_id: string;
  scope: "personal" | "organization" | "project";
  project_id: string | null;
  model_id: string;
  display_name: string;
  provider: string;
  model_name: string;
  api_format: "chat_completions" | "responses";
  base_url: string;
  credential_id: string | null;
  context_window: number;
  input_modalities: string[];
  reasoning_efforts: string[];
  is_default: boolean;
  enabled: boolean;
  last_test_status: string | null;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
}

export function modelConfigsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/model-configs`;
  return {
    list: (projectId?: string) =>
      jsonRequest<ModelConfigItem[]>(projectId ? `${root}?project_id=${encodeURIComponent(projectId)}` : root, { headers }),
    create: (body: {
      scope?: "personal" | "organization" | "project";
      project_id?: string | null;
      model_id: string;
      display_name: string;
      provider?: string;
      model_name: string;
      api_format?: "chat_completions" | "responses";
      base_url: string;
      credential_id?: string | null;
      context_window?: number;
      input_modalities?: string[];
      reasoning_efforts?: string[];
      is_default?: boolean;
      enabled?: boolean;
    }) =>
      jsonRequest<ModelConfigItem>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    update: (configId: string, body: Partial<ModelConfigItem>) =>
      jsonRequest<ModelConfigItem>(`${root}/${configId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    remove: (configId: string) =>
      jsonRequest<void>(`${root}/${configId}`, { method: "DELETE", headers }),
    test: (configId: string) =>
      jsonRequest<{ ok: boolean; latency_ms?: number; error?: string; status?: string }>(`${root}/${configId}/test`, {
        method: "POST",
        headers,
      }),
  };
}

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
  const headers = authHeaders(session);
  const root = `${API_BASE}/credentials`;
  return {
    list: async (params?: { scope?: CredentialItem["scope"]; project_id?: string | null }) => {
      const qs = new URLSearchParams();
      if (params?.scope) qs.set("scope", params.scope);
      if (params?.project_id) qs.set("project_id", params.project_id);
      const suffix = qs.toString() ? `?${qs}` : "";
      const items = await jsonRequest<Array<CredentialItem & { revoked?: boolean }>>(`${root}${suffix}`, { headers });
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
    }) =>
      jsonRequest<CredentialItem>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    rotate: (credentialId: string, secretPayload: Record<string, string>) =>
      jsonRequest<CredentialItem>(`${root}/${credentialId}/rotate`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ secret_payload: secretPayload }),
      }),
    revoke: (credentialId: string) =>
      jsonRequest<{ credential_id: string; revoked: boolean }>(`${root}/${credentialId}/revoke`, {
        method: "POST",
        headers,
      }),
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
  const headers = authHeaders(session);
  const root = `${API_BASE}/credentials/browser-session`;
  return {
    syncCdp: (body: {
      name?: string;
      allowed_domains: string[];
      cdp_url?: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      base_url?: string | null;
    }) =>
      jsonRequest<BrowserSessionSummary>(`${root}/sync-cdp`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    importSession: (body: {
      name?: string;
      allowed_domains: string[];
      source_format: "cookie_header" | "curl" | "storage_state";
      payload: string;
      user_confirmed: boolean;
      create_connector?: boolean;
      base_url?: string | null;
    }) =>
      jsonRequest<BrowserSessionSummary>(`${root}/import`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    meta: (credentialId: string) =>
      jsonRequest<BrowserSessionSummary>(`${API_BASE}/credentials/${encodeURIComponent(credentialId)}/browser-session/meta`, {
        headers,
      }),
  };
}

export interface SkillItem {
  skill_id: string;
  scope: "builtin" | "personal" | "project" | "organization";
  project_id?: string | null;
  slug: string;
  name: string;
  description: string;
  license?: string | null;
  compatibility?: string | null;
  allowed_tools: string[];
  active_version: string;
  enabled: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface SkillVersionItem {
  skill_id: string;
  version_sha256: string;
  scope: string;
  source_type: string;
  source_ref: string | null;
  size_bytes: number;
  file_list: string[];
  created_at: string;
}

export function skillsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/skills`;
  return {
    list: (params?: { scope?: "builtin" | "personal" | "project" | "organization"; project_id?: string | null }) => {
      const qs = new URLSearchParams();
      if (params?.scope) qs.set("scope", params.scope);
      if (params?.project_id) qs.set("project_id", params.project_id);
      const suffix = qs.toString() ? `?${qs}` : "";
      return jsonRequest<SkillItem[]>(`${root}${suffix}`, { headers });
    },
    upload: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      files: Record<string, string>;
      source_ref?: string;
    }) =>
      jsonRequest<{ skill: SkillItem; version: SkillVersionItem }>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    importZip: (file: File, scope: "personal" | "project" | "organization", projectId?: string | null) => {
      const form = new FormData();
      form.append("file", file);
      form.append("scope", scope);
      if (projectId) form.append("project_id", projectId);
      return jsonRequest<{ skill: SkillItem; version: SkillVersionItem }>(`${root}/import/zip`, {
        method: "POST",
        headers,
        body: form,
      });
    },
    importGit: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      repo_url: string;
      ref: string;
      subpath?: string;
    }) =>
      jsonRequest<{ skill: SkillItem; version: SkillVersionItem }>(`${root}/import/git`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    versions: (skillId: string) => jsonRequest<SkillVersionItem[]>(`${root}/${skillId}/versions`, { headers }),
    update: (skillId: string, body: { enabled?: boolean; active_version?: string }) =>
      jsonRequest<SkillItem>(`${root}/${skillId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    remove: (skillId: string) => jsonRequest<void>(`${root}/${skillId}`, { method: "DELETE", headers }),
    test: (skillId: string, versionSha256?: string) =>
      jsonRequest<{ ok: boolean; readable: boolean; read_only_enforced: boolean; mount_path: string }>(
        `${root}/${skillId}/test`,
        {
          method: "POST",
          headers: { ...headers, "Content-Type": "application/json" },
          body: JSON.stringify({ version_sha256: versionSha256 ?? null }),
        },
      ),
  };
}

export interface ConnectorDefinitionItem {
  definition_id: string;
  scope: "personal" | "project" | "organization";
  project_id?: string | null;
  slug: string;
  display_name: string;
  description: string;
  transport: "streamable_http" | "stdio" | "http_session";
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

export function connectorsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/connectors`;
  return {
    listInstallations: () => jsonRequest<ConnectorBundleItem[]>(`${root}/installations`, { headers }),
    createDefinition: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      slug: string;
      display_name: string;
      description?: string;
      transport: "streamable_http" | "stdio" | "http_session";
      endpoint_url?: string | null;
      stdio_command?: string | null;
      stdio_args?: string[];
      stdio_env_allowlist?: string[];
      auth_type: "none" | "api_key" | "bearer" | "oauth" | "browser_session";
      api_key_header?: string;
      oauth_config?: Record<string, unknown>;
    }) =>
      jsonRequest<ConnectorDefinitionItem>(`${root}/definitions`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    createInstallation: (body: {
      definition_id: string;
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      auth_mode?: ConnectorInstallationItem["auth_mode"];
      service_credential_id?: string | null;
    }) =>
      jsonRequest<ConnectorInstallationItem>(`${root}/installations`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    updateInstallation: (
      installationId: string,
      body: { enabled?: boolean; tool_policies?: Record<string, string> },
    ) =>
      jsonRequest<ConnectorInstallationItem>(`${root}/installations/${installationId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    revokeInstallation: (installationId: string) =>
      jsonRequest<void>(`${root}/installations/${installationId}`, { method: "DELETE", headers }),
    testInstallation: (installationId: string) =>
      jsonRequest<{ ok: boolean; tool_count?: number; error?: string; tools: ConnectorInstallationItem["cached_tools"] }>(
        `${root}/installations/${installationId}/test`,
        { method: "POST", headers },
      ),
    connectPersonal: (
      installationId: string,
      body: { credential_id?: string | null; secret_payload?: Record<string, string>; account_label?: string },
    ) =>
      jsonRequest<ConnectorConnectionItem>(`${root}/installations/${installationId}/connect`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    revokeConnection: (connectionId: string) =>
      jsonRequest<void>(`${root}/connections/${connectionId}`, { method: "DELETE", headers }),
    createGrant: (body: {
      installation_id: string;
      principal_id?: string | null;
      allowed_tools?: string[];
      tool_policies?: Record<string, "allow" | "ask" | "deny">;
      max_calls_per_run?: number;
    }) =>
      jsonRequest<{ grant_id: string }>(`${root}/grants`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    startOAuth: (installationId: string, redirectUri: string) =>
      jsonRequest<{ authorization_url: string; state: string }>(`${root}/installations/${installationId}/oauth/start`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ redirect_uri: redirectUri }),
      }),
    completeOAuth: (installationId: string, body: { code: string; state: string; redirect_uri: string; account_label?: string }) =>
      jsonRequest<ConnectorConnectionItem>(`${root}/installations/${installationId}/oauth/callback`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
  };
}

// ---------------------------------------------------------------------------
// AI-native Workflow APIs (Sprint F3)
// ---------------------------------------------------------------------------

export type WorkflowNodeType =
  | "input"
  | "file_parse"
  | "llm"
  | "tool"
  | "knowledge"
  | "code"
  | "condition"
  | "parallel"
  | "merge"
  | "human_review"
  | "output";

export type WorkflowEdgeKind = "normal" | "loop_back";

export interface WorkflowOutputFieldSpec {
  type?: "string" | "number" | "boolean" | "array" | "object";
  description?: string;
  required?: boolean;
  enum?: string[];
}

export interface WorkflowStateFieldSpec {
  type?: "string" | "number" | "boolean" | "json" | "list";
  default?: unknown;
  reducer?: "replace" | "append" | "merge";
  description?: string;
}

export interface WorkflowConditionCase {
  id: string;
  label?: string;
  expression: string;
}

export type WorkflowRunStatus =
  | "PENDING"
  | "READY"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "COMPLETED"
  | "FAILED"
  | "SKIPPED"
  | "CANCELLING"
  | "CANCELLED";

export interface WorkflowNodeSpec {
  id: string;
  type: WorkflowNodeType;
  title?: string;
  system_prompt?: string;
  instruction?: string;
  query?: string;
  file_source?: string;
  file_ids?: string[];
  parse_mode?: "auto" | "text" | "table" | "template";
  expression?: string;
  cases?: WorkflowConditionCase[];
  code?: string;
  code_language?: "python";
  model_id?: string | null;
  reasoning_effort?: "default" | "quick" | "think" | "deep";
  temperature?: number | null;
  response_format?: "text" | "json_schema";
  output_schema?: Record<string, WorkflowOutputFieldSpec>;
  skill_refs?: Record<string,string>[];
  failure_policy?: { on_error: "fail" | "skip" | "fallback"; fallback_value?: unknown };
  knowledge_space_ids?: string[];
  connector_id?: string | null;
  tool_name?: string | null;
  tool_args?: Record<string, unknown>;
  credential_slot?: string | null;
  has_side_effect?: boolean;
  review_prompt?: string;
  review_fields?: Array<Record<string, unknown>>;
  reviewer_principal_ids?: string[];
  reviewer_roles?: string[];
  allow_agent_review?: boolean;
  allow_skip?: boolean;
  artifact_type?: string | null;
  artifact_filename?: string | null;
  input_mapping?: Record<string, string>;
  state_updates?: Record<string, string>;
  position?: { x: number; y: number } | null;
}

export interface WorkflowTool {
  connector_id: string;
  connector_name: string;
  connector_slug?: string;
  scope?: "personal" | "organization" | string;
  name: string;
  remote_name: string;
  description: string;
  mutating?: boolean;
  input_schema?: Record<string, unknown>;
}

export interface WorkflowInputSpec {
  type?: "string" | "number" | "boolean" | "date_range" | "file" | "json";
  description?: string;
  required?: boolean;
  default?: unknown;
}

export interface WorkflowEdgeSpec {
  id?: string | null;
  source: string;
  target: string;
  condition_label?: string | null;
  edge_kind?: WorkflowEdgeKind;
  max_iterations?: number;
  stagnation_key?: string | null;
}

export interface WorkflowDSL {
  schema_version?: string;
  name: string;
  description?: string;
  inputs?: Record<string, WorkflowInputSpec>;
  state_schema?: Record<string, WorkflowStateFieldSpec>;
  nodes: WorkflowNodeSpec[];
  edges: WorkflowEdgeSpec[];
  budget?: {
    max_steps?: number;
    max_tokens?: number;
    max_duration_seconds?: number;
    max_parallel_nodes?: number;
  };
}

export interface WorkflowValidationIssue {
  severity: "error" | "warning";
  code: string;
  message: string;
  node_id?: string | null;
}

export interface WorkflowValidationReport {
  valid: boolean;
  issues: WorkflowValidationIssue[];
}

export interface WorkflowItem {
  workflow_id: string;
  tenant_id: string;
  workspace_id: string;
  project_id: string | null;
  project_name?: string | null;
  linked_project_ids?: string[];
  linked_project_names?: string[];
  owner_principal_id: string;
  visibility: "personal" | "project" | "tenant";
  name: string;
  description: string;
  draft_dsl: WorkflowDSL;
  latest_version_num: number;
  published_version_id: string | null;
  source_conversation_id: string | null;
  source_branch_id: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  validation?: WorkflowValidationReport;
  changes?: string[];
  versions?: WorkflowVersionItem[];
  schedules?: WorkflowScheduleItem[];
  // Summary fields returned by GET /workflows (strictly separating definition, schedule, and run states)
  definition_status?: "draft" | "published" | "archived";
  node_count?: number;
  schedule_status?: "active" | "paused" | "none";
  trigger_type?: "manual" | "schedule";
  latest_trigger_type?: "manual" | "test" | "schedule" | null;
  cron_expr?: string | null;
  next_run_at?: string | null;
  latest_run_id?: string | null;
  latest_run_status?: WorkflowRunStatus | null;
  latest_run_at?: string | null;
  active_run_count?: number;
  waiting_human_count?: number;
}

export interface WorkflowVersionItem {
  version_id: string;
  workflow_id: string;
  version_num: number;
  dsl: WorkflowDSL;
  dsl_hash: string;
  created_by: string;
  created_at: string;
}

export interface WorkflowNodeTokenUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  cached_tokens?: number;
}

export interface WorkflowNodeRunMetrics {
  duration_ms?: number;
  exec_duration_ms?: number;
  wait_duration_ms?: number;
  waiting_since?: string;
  result_count?: number;
  file_count?: number;
  row_count?: number;
  page_count?: number;
  sheet_count?: number;
  model?: string;
  usage?: WorkflowNodeTokenUsage;
  rounds?: Array<{ attempt: number; metrics?: Omit<WorkflowNodeRunMetrics, "rounds"> }>;
}

export interface WorkflowNodeLogEntry {
  ts: string;
  level: "info" | "success" | "warn" | "error";
  message: string;
  detail?: string;
}

export interface WorkflowNodeRunItem {
  node_run_id: string;
  workflow_run_id: string;
  node_id: string;
  node_type: WorkflowNodeType;
  attempt: number;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  output_text: string;
  output_data: Record<string, unknown>;
  artifact_ids: string[];
  agent_run_id: string | null;
  runtime_thread_id: string | null;
  pending_interaction: Record<string, unknown> | null;
  error_message: string | null;
  side_effect_committed: boolean;
  started_at: string | null;
  completed_at: string | null;
  metrics?: WorkflowNodeRunMetrics | null;
  logs?: WorkflowNodeLogEntry[];
}

export interface WorkflowRunItem {
  workflow_run_id: string;
  workflow_id: string;
  version_id: string | null;
  workspace_id: string;
  principal_id: string;
  trigger_type: "manual" | "test" | "schedule";
  schedule_id: string | null;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  outputs: Record<string, unknown>;
  dsl_snapshot: WorkflowDSL;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  nodes?: WorkflowNodeRunItem[];
}

export interface WorkflowScheduleItem {
  schedule_id: string;
  workflow_id: string;
  version_id: string;
  name: string;
  schedule_type: "once" | "cron" | "interval";
  cron_expr: string | null;
  timezone: string;
  inputs: Record<string, unknown>;
  status: "active" | "paused" | "revoked";
  next_run_at: string | null;
  last_run_at: string | null;
  last_workflow_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export function workflowsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/workflows`;
  return {
    list: (
      includeArchived = false,
      opts?: { project_id?: string | null; visibility?: "personal" | "project" | "tenant" | null },
    ) => {
      const qs = new URLSearchParams();
      if (includeArchived) qs.set("include_archived", "true");
      if (opts?.project_id) qs.set("project_id", opts.project_id);
      if (opts?.visibility) qs.set("visibility", opts.visibility);
      const suffix = qs.toString() ? `?${qs}` : "";
      return jsonRequest<WorkflowItem[]>(`${root}${suffix}`, { headers });
    },
    get: (workflowId: string) => jsonRequest<WorkflowItem>(`${root}/${workflowId}`, { headers }),
    create: (body: {
      workspace_id?: string;
      project_id?: string | null;
      visibility?: "personal" | "project" | "tenant";
      dsl: WorkflowDSL;
    }) =>
      jsonRequest<WorkflowItem>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: session.workspaceId, ...body }),
      }),
    tools: (workflowId: string) => jsonRequest<WorkflowTool[]>(`${root}/${workflowId}/tools`, { headers }),
    validate: (workflowId: string) =>
      jsonRequest<WorkflowValidationReport>(`${root}/${workflowId}/validate`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: "{}",
      }),
    updateDraft: (workflowId: string, dsl: WorkflowDSL) =>
      jsonRequest<WorkflowItem>(`${root}/${workflowId}/draft`, {
        method: "PUT",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ dsl }),
      }),
    patchDraft: (workflowId: string, operations: Array<Record<string, unknown>>) =>
      jsonRequest<WorkflowItem>(`${root}/${workflowId}/draft`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ operations }),
      }),
    publish: (workflowId: string) =>
      jsonRequest<WorkflowVersionItem>(`${root}/${workflowId}/publish`, { method: "POST", headers }),
    listVersions: (workflowId: string) =>
      jsonRequest<WorkflowVersionItem[]>(`${root}/${workflowId}/versions`, { headers }),
    archive: (workflowId: string, archived = true) =>
      jsonRequest<WorkflowItem>(`${root}/${workflowId}/archive?archived=${archived ? "true" : "false"}`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ archived }),
      }),
    ensureConversation: (workflowId: string) =>
      jsonRequest<{ workflow_id: string; conversation_id: string; branch_id: string }>(
        `${root}/${workflowId}/conversation`,
        {
          method: "POST",
          headers,
        },
      ),
    startRun: (
      workflowId: string,
      body: { trigger_type?: "manual" | "test"; version_id?: string | null; inputs?: Record<string, unknown>; execute_inline?: boolean } = {},
    ) =>
      jsonRequest<WorkflowRunItem>(`${root}/${workflowId}/runs`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    listRuns: (workflowId: string, limit = 20) =>
      jsonRequest<WorkflowRunItem[]>(`${root}/${workflowId}/runs?limit=${limit}`, { headers }),
    getRun: (workflowRunId: string) =>
      jsonRequest<WorkflowRunItem>(`${API_BASE}/workflow-runs/${workflowRunId}`, { headers }),
    respondReview: (
      workflowRunId: string,
      nodeId: string,
      body: { approved: boolean; action?: "submit" | "approve" | "reject" | "skip"; comment?: string; values?: Record<string, unknown>; execute_inline?: boolean },
    ) =>
      jsonRequest<WorkflowRunItem>(`${API_BASE}/workflow-runs/${workflowRunId}/nodes/${nodeId}/respond`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    resumeRun: (workflowRunId: string, body: { retry_node_id?: string | null; replay_downstream?: boolean; execute_inline?: boolean } = {}) =>
      jsonRequest<WorkflowRunItem>(`${API_BASE}/workflow-runs/${workflowRunId}/resume`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    cancelRun: (workflowRunId: string) =>
      jsonRequest<WorkflowRunItem>(`${API_BASE}/workflow-runs/${workflowRunId}/cancel`, { method: "POST", headers }),
    listSchedules: (workflowId?: string) => {
      const qs = workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : "";
      return jsonRequest<WorkflowScheduleItem[]>(`${API_BASE}/workflow-schedules${qs}`, { headers });
    },
    createSchedule: (
      workflowId: string,
      body: {
        name: string;
        schedule_type: "once" | "cron" | "interval";
        cron_expr?: string | null;
        run_at?: string | null;
        timezone?: string;
        inputs?: Record<string, unknown>;
      },
    ) =>
      jsonRequest<WorkflowScheduleItem>(`${root}/${workflowId}/schedules`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    updateSchedule: (scheduleId: string, body: { status?: "active" | "paused"; cron_expr?: string; timezone?: string; name?: string }) =>
      jsonRequest<WorkflowScheduleItem>(`${API_BASE}/workflow-schedules/${scheduleId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    deleteSchedule: (scheduleId: string) =>
      jsonRequest<void>(`${API_BASE}/workflow-schedules/${scheduleId}`, { method: "DELETE", headers }),
  };
}

// ---------------------------------------------------------------------------
// Dots-style Group Collaboration APIs (Sprint F4)
// ---------------------------------------------------------------------------

export interface TenantMemberItem {
  principal_id: string;
  role: string;
  display_name?: string;
  email?: string;
}

export function fetchTenantMembers(session: AuthSession): Promise<TenantMemberItem[]> {
  return jsonRequest<TenantMemberItem[]>(`${API_BASE}/tenants/members`, { headers: authHeaders(session) });
}

export function updateProfile(
  session: AuthSession,
  body: { display_name: string },
): Promise<{ principal_id: string; email: string; display_name: string }> {
  return jsonRequest<{ principal_id: string; email: string; display_name: string }>(`${API_BASE}/me`, {
    method: "PATCH",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export interface GroupItem {
  group_id: string;
  tenant_id: string;
  workspace_id: string;
  scope?: "personal" | "project" | "organization";
  project_id?: string | null;
  project_name?: string | null;
  linked_project_ids?: string[];
  linked_project_names?: string[];
  execution_source_summary?: string | null;
  conversation_id: string;
  default_branch_id: string;
  name: string;
  description: string;
  default_agent_id: string | null;
  knowledge_space_ids: string[];
  connector_ids: string[];
  max_collab_rounds: number;
  max_concurrency: number;
  max_delegation_depth: number;
  token_budget: number;
  archived: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
  // Real backend summary fields returned by GET /groups
  agent_count?: number;
  member_count?: number;
  last_message_preview?: string | null;
  last_message_sender?: string | null;
  last_activity_at?: string;
  running_agent_count?: number;
  waiting_action_count?: number;
}

export interface GroupMemberItem {
  group_id: string;
  principal_id: string;
  role: "owner" | "member";
  display_name: string;
  email: string;
  joined_at: string;
}

export interface GroupAgentItem {
  agent_id: string;
  group_id: string;
  name: string;
  avatar: string;
  role_description: string;
  model_id: string;
  skill_ids: string[];
  connector_ids: string[];
  knowledge_space_ids: string[];
  max_tokens: number;
  is_default: boolean;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface GroupReactionReactor {
  kind: "user" | "agent";
  id: string;
  name: string;
}

export interface GroupReactionSummary {
  emoji: string;
  count: number;
  reacted_by_me: boolean;
  reactors: GroupReactionReactor[];
}

export interface GroupRolePreset {
  role_id: string;
  name: string;
  role_description: string;
}

export interface GroupTeamPreset {
  team_id: string;
  name: string;
  role_ids: string[];
  role_names: string[];
  default_role_id: string;
  default_role_name: string;
  goal: string;
}

export interface GroupPresetsResponse {
  roles: GroupRolePreset[];
  teams: GroupTeamPreset[];
}

export interface GroupMessageItem {
  node_id: string;
  branch_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  run_id: string | null;
  attachments: MessageAttachment[];
  created_at: string;
  sender_kind: "user" | "agent" | "system";
  sender_id: string;
  sender_name: string;
  sender_avatar: string;
  reply_to_node_id: string | null;
  mentions: string[];
  proactive: boolean;
  reactions?: GroupReactionSummary[];
}

export type GroupTaskStatus =
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export interface GroupTaskItem {
  task_id: string;
  group_id: string;
  trigger_message_id: string | null;
  initiator_principal_id: string;
  owner_agent_id: string | null;
  parent_task_id: string | null;
  status: GroupTaskStatus;
  round_count: number;
  delegation_depth: number;
  max_rounds: number;
  max_depth: number;
  run_id: string | null;
  error_message: string | null;
  latest_summary?: string | null;
  has_trace?: boolean;
  created_at: string;
  updated_at: string;
}

export interface GroupTaskTraceStep {
  id: string;
  kind: string;
  status: string;
  summary: string;
  timestamp?: string | null;
  duration_ms?: number | null;
  search_kind?: string;
  source_count?: number;
}

export interface GroupTaskTraceDetail {
  task_id: string;
  group_id: string;
  run_id: string | null;
  status: GroupTaskStatus;
  error_message: string | null;
  latest_summary: string | null;
  has_trace: boolean;
  steps: GroupTaskTraceStep[];
  created_at: string;
  updated_at: string;
}

export interface GroupDetailResponse {
  group: GroupItem;
  members: GroupMemberItem[];
  agents: GroupAgentItem[];
}

export function groupsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/groups`;
  return {
    list: (
      includeArchived = false,
      opts?: { project_id?: string | null; scope?: "personal" | "project" | "organization" | null },
    ) => {
      const qs = new URLSearchParams();
      if (includeArchived) qs.set("include_archived", "true");
      if (opts?.project_id) qs.set("project_id", opts.project_id);
      if (opts?.scope) qs.set("scope", opts.scope);
      const suffix = qs.toString() ? `?${qs}` : "";
      return jsonRequest<GroupItem[]>(`${root}${suffix}`, { headers });
    },
    presets: () => jsonRequest<GroupPresetsResponse>(`${root}/presets`, { headers }),
    applyTeamPreset: (groupId: string, teamId: string) =>
      jsonRequest<GroupAgentItem[]>(`${root}/${groupId}/presets/${encodeURIComponent(teamId)}`, {
        method: "POST",
        headers,
      }),
    create: (body: {
      name: string;
      description?: string;
      scope?: "personal" | "project" | "organization";
      project_id?: string | null;
      member_principal_ids?: string[];
      knowledge_space_ids?: string[];
    }) =>
      jsonRequest<GroupItem>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    detail: (groupId: string) => jsonRequest<GroupDetailResponse>(`${root}/${groupId}`, { headers }),
    update: (
      groupId: string,
      body: Partial<{
        name: string;
        description: string;
        default_agent_id: string;
        knowledge_space_ids: string[];
        connector_ids: string[];
        max_collab_rounds: number;
        max_delegation_depth: number;
        archived: boolean;
      }>,
    ) =>
      jsonRequest<GroupItem>(`${root}/${groupId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    inviteMember: (groupId: string, principalId: string, role: "owner" | "member" = "member") =>
      jsonRequest<GroupMemberItem>(`${root}/${groupId}/members`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ principal_id: principalId, role }),
      }),
    removeMember: (groupId: string, principalId: string) =>
      jsonRequest<void>(`${root}/${groupId}/members/${principalId}`, { method: "DELETE", headers }),
    addAgent: (
      groupId: string,
      body: {
        name: string;
        role_description?: string;
        model_id?: string;
        is_default?: boolean;
        knowledge_space_ids?: string[];
      },
    ) =>
      jsonRequest<GroupAgentItem>(`${root}/${groupId}/agents`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    updateAgent: (groupId: string, agentId: string, body: Partial<GroupAgentItem>) =>
      jsonRequest<GroupAgentItem>(`${root}/${groupId}/agents/${agentId}`, {
        method: "PATCH",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    removeAgent: (groupId: string, agentId: string) =>
      jsonRequest<void>(`${root}/${groupId}/agents/${agentId}`, { method: "DELETE", headers }),
    messages: (groupId: string) => jsonRequest<GroupMessageItem[]>(`${root}/${groupId}/messages`, { headers }),
    tasks: (groupId: string, limit = 30, offset = 0) =>
      jsonRequest<GroupTaskItem[]>(`${root}/${groupId}/tasks?limit=${limit}&offset=${offset}`, { headers }),
    tasksPage: async (
      groupId: string,
      limit = 30,
      offset = 0,
    ): Promise<{ items: GroupTaskItem[]; hasMore: boolean }> => {
      const resp = await fetch(`${root}/${groupId}/tasks?limit=${limit}&offset=${offset}`, { headers });
      if (!resp.ok) {
        const text = await resp.text().catch(() => "");
        throw new Error(text || `HTTP ${resp.status}`);
      }
      const items = (await resp.json()) as GroupTaskItem[];
      const hasMore = resp.headers.get("X-Has-More") === "true";
      return { items: Array.isArray(items) ? items : [], hasMore };
    },
    taskTrace: (groupId: string, taskId: string) =>
      jsonRequest<GroupTaskTraceDetail>(`${root}/${groupId}/tasks/${encodeURIComponent(taskId)}/trace`, {
        headers,
      }),
    stopTasks: (groupId: string) =>
      jsonRequest<GroupTaskItem[]>(`${root}/${groupId}/tasks/stop`, {
        method: "POST",
        headers,
      }),
    reactMessage: (
      groupId: string,
      nodeId: string,
      emoji: string,
      action: "add" | "remove" | "toggle" = "toggle",
    ) =>
      jsonRequest<{
        node_id: string;
        emoji: string;
        action: "add" | "remove";
        reactions: GroupReactionSummary[];
      }>(`${root}/${groupId}/messages/${encodeURIComponent(nodeId)}/reactions`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ emoji, action }),
      }),
    postMessage: (
      groupId: string,
      body: { content: string; reply_to_node_id?: string | null; attachment_ids?: string[]; trigger_agents?: boolean },
    ) =>
      jsonRequest<{
        message: GroupMessageItem;
        routing_mode: string;
        triggered_agent_ids: string[];
        tasks?: Array<{
          task_id: string;
          owner_agent_id: string | null;
          status: string;
          error_message?: string | null;
        }>;
        replies: GroupMessageItem[];
      }>(`${root}/${groupId}/messages`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
  };
}

export function subscribeGroupEvents(
  session: AuthSession,
  groupId: string,
  onEvent: (event: { type: string; group_id: string; node_id?: string; emoji?: string }) => void,
  signal: AbortSignal,
): void {
  const url = `${API_BASE}/groups/${encodeURIComponent(groupId)}/events`;
  void (async () => {
    try {
      const resp = await fetch(url, {
        method: "GET",
        headers: { ...authHeaders(session), Accept: "text/event-stream" },
        signal,
      });
      if (!resp.ok || !resp.body) return;
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() ?? "";
        for (const chunk of chunks) {
          const dataLine = chunk
            .split("\n")
            .find((line) => line.startsWith("data:"));
          if (!dataLine) continue;
          const raw = dataLine.slice(5).trim();
          if (!raw) continue;
          try {
            const parsed = JSON.parse(raw) as { type?: string; group_id?: string; node_id?: string; emoji?: string };
            if (parsed.type) {
              onEvent({
                type: parsed.type,
                group_id: parsed.group_id ?? groupId,
                node_id: parsed.node_id,
                emoji: parsed.emoji,
              });
            }
          } catch {
            // Ignore malformed keepalive frames.
          }
        }
      }
    } catch {
      // Aborted or disconnected; polling continues as fallback.
    }
  })();
}
