import { type AuthSession, type TenantSpace, API_BASE, apiClient, jsonRequest, request, segment } from "./transport";

const LEGACY_AUTH_TOKEN_KEY = "dap.authToken";

/** Remove any legacy localStorage token; access tokens are kept in-memory only and refresh tokens live in HttpOnly cookies. */
export function clearStoredAuthToken(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(LEGACY_AUTH_TOKEN_KEY);
  } catch {
    // Ignore storage errors.
  }
}

export function getStoredAuthToken(): string | null {
  return null;
}

export function setStoredAuthToken(_token: string): void {
  clearStoredAuthToken();
}

export function activeSpaceStorageKey(principalId: string): string {
  return `dap.activeSpaceId.${principalId}`;
}

export function getStoredActiveSpaceId(principalId: string): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(activeSpaceStorageKey(principalId));
  } catch {
    return null;
  }
}

export function setStoredActiveSpaceId(principalId: string, tenantId: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(activeSpaceStorageKey(principalId), tenantId);
  } catch {
    // Ignore storage quota errors.
  }
}

export function clearStoredActiveSpaceId(principalId: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(activeSpaceStorageKey(principalId));
  } catch {
    // Ignore storage errors.
  }
}

async function createSpace(token: string, name: string, slug: string, personal: boolean): Promise<TenantSpace> {
  const created = await jsonRequest<{ tenant_id: string; name: string; slug: string; personal_workspace_id: string }>(
    `${API_BASE}/tenants`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ name, slug }),
    },
  );
  return {
    tenant_id: created.tenant_id, role: "org_owner", tenant_name: created.name, tenant_slug: created.slug,
    workspace_id: created.personal_workspace_id, is_personal: personal,
  };
}

export async function restoreSessionFromToken(token: string): Promise<AuthSession> {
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

  const saved = getStoredActiveSpaceId(me.principal_id);
  let active = spaces.find((space) => space.tenant_id === saved) ?? spaces[0];
  if (!active) {
    const slug = `ws-${me.principal_id.slice(-8).toLowerCase()}`;
    active = await createSpace(token, `${me.display_name} 的个人空间`, slug, true);
    spaces = [active];
  } else if (!active.workspace_id) {
    const workspaces = await jsonRequest<Array<{ workspace_id: string; kind: string }>>(`${API_BASE}/workspaces`, {
      headers: { Authorization: `Bearer ${token}`, "X-Tenant-Id": active.tenant_id },
    });
    active.workspace_id = (workspaces.find((w) => w.kind === "personal") ?? workspaces[0])?.workspace_id ?? "";
  }

  setStoredActiveSpaceId(me.principal_id, active.tenant_id);
  return {
    token,
    principalId: me.principal_id,
    email: me.email,
    displayName: me.display_name,
    tenantId: active.tenant_id,
    workspaceId: active.workspace_id,
    tenantName: active.tenant_name,
    role: active.role,
    spaces,
  };
}

export async function refreshSessionFromCookie(): Promise<AuthSession> {
  clearStoredAuthToken();
  const res = await jsonRequest<{ access_token: string }>(`${API_BASE}/auth/refresh`, {
    method: "POST",
    credentials: "same-origin",
  });
  return restoreSessionFromToken(res.access_token);
}

export async function loginWithPassword(email: string, password: string): Promise<AuthSession> {
  clearStoredAuthToken();
  const res = await jsonRequest<{ access_token: string }>(`${API_BASE}/auth/login`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: email.trim(), password }),
  });
  return restoreSessionFromToken(res.access_token);
}

export async function registerWithPassword(
  email: string,
  password: string,
  displayName: string,
): Promise<AuthSession> {
  clearStoredAuthToken();
  const res = await jsonRequest<{ access_token: string }>(`${API_BASE}/auth/register`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: email.trim(), password, display_name: displayName.trim() }),
  });
  return restoreSessionFromToken(res.access_token);
}

export async function logoutSession(token?: string | null): Promise<void> {
  clearStoredAuthToken();
  if (!token) return;
  try {
    await request(`${API_BASE}/auth/logout`, {
      method: "POST",
      credentials: "same-origin",
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    // Ignore network or already-expired token errors on logout.
  }
}

export async function bootstrapDevSession(email = "dev@deep-agent.local", displayName = "Workspace User"): Promise<AuthSession> {
  const tokRes = await jsonRequest<{ access_token: string }>(`${API_BASE}/auth/dev-token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, display_name: displayName }),
  });
  return restoreSessionFromToken(tokRes.access_token);
}

export async function fetchMySpaces(token: string): Promise<TenantSpace[]> {
  const me = await jsonRequest<{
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
  return me.memberships.map((m) => ({
    tenant_id: m.tenant_id,
    role: m.role,
    tenant_name: m.tenant_name || m.tenant_id,
    tenant_slug: m.tenant_slug || "",
    workspace_id: m.workspace_id || "",
    is_personal: Boolean(m.is_personal),
  }));
}

export async function createTenantSpace(session: AuthSession, name: string): Promise<TenantSpace> {
  const slug = `org-${Math.random().toString(36).slice(2, 10)}`;
  return createSpace(session.token, name.trim(), slug, false);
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
  return apiClient(session).post("/tenants/members", payload);
}

export function updateTenantMemberRole(
  session: AuthSession,
  principalId: string,
  role: "org_owner" | "org_admin" | "member",
): Promise<{ tenant_id: string; principal_id: string; role: string }> {
  return apiClient(session).patch(`/tenants/members/${segment(principalId)}`, { role });
}

export async function removeTenantMember(
  session: AuthSession,
  principalId: string,
  reassignProjectsTo?: string,
): Promise<void> {
  await apiClient(session).delete(`/tenants/members/${segment(principalId)}`, { reassign_projects_to: reassignProjectsTo });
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
  return apiClient(session).post("/tenants/transfer-ownership", {
      target_principal_id: targetPrincipalId,
      keep_former_as_admin: keepFormerAsAdmin,
    });
}

export async function deleteCurrentTenant(session: AuthSession): Promise<void> {
  await apiClient(session).delete("/tenants/current");
}

export interface TenantMemberItem {
  principal_id: string;
  role: string;
  display_name?: string;
  email?: string;
}

export function fetchTenantMembers(session: AuthSession): Promise<TenantMemberItem[]> {
  return apiClient(session).get("/tenants/members");
}

export function updateProfile(
  session: AuthSession,
  body: { display_name: string },
): Promise<{ principal_id: string; email: string; display_name: string }> {
  return apiClient(session).patch("/me", body);
}
