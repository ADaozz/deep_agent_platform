import { type AuthSession, apiClient, segment } from "./transport";
import { type LibraryFile } from "./files";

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

export function fetchProjects(session: AuthSession, includeArchived = false): Promise<ProjectItem[]> {
  return apiClient(session).get("/projects", { include_archived: includeArchived || undefined });
}

export function createProject(session: AuthSession, name: string): Promise<ProjectItem> {
  return apiClient(session).post("/projects", { workspace_id: session.workspaceId, name: name.trim(), description: "" });
}

export function updateProject(
  session: AuthSession,
  projectId: string,
  body: { name?: string; description?: string; archived?: boolean },
): Promise<ProjectItem> {
  return apiClient(session).patch(`/projects/${segment(projectId)}`, body);
}

export function fetchProjectFiles(session: AuthSession, projectId: string): Promise<LibraryFile[]> {
  return apiClient(session).get(`/projects/${segment(projectId)}/files`);
}

export async function attachProjectFile(session: AuthSession, projectId: string, fileId: string): Promise<void> {
  await apiClient(session).put(`/projects/${segment(projectId)}/files/${segment(fileId)}`);
}

export async function detachProjectFile(session: AuthSession, projectId: string, fileId: string): Promise<void> {
  await apiClient(session).delete(`/projects/${segment(projectId)}/files/${segment(fileId)}`);
}

export function fetchProjectMembers(session: AuthSession, projectId: string): Promise<ProjectMemberItem[]> {
  return apiClient(session).get(`/projects/${segment(projectId)}/members`);
}

export function addProjectMember(
  session: AuthSession,
  projectId: string,
  principalId: string,
  role: ProjectMemberItem["role"] = "editor",
): Promise<ProjectMemberItem> {
  return apiClient(session).post(`/projects/${segment(projectId)}/members`, { principal_id: principalId, role });
}

export function updateProjectMemberRole(
  session: AuthSession,
  projectId: string,
  principalId: string,
  role: ProjectMemberItem["role"],
): Promise<ProjectMemberItem> {
  return apiClient(session).patch(`/projects/${segment(projectId)}/members/${segment(principalId)}`, { role });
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
  return apiClient(session).post(`/projects/${segment(projectId)}/transfer-ownership`, {
      target_principal_id: targetPrincipalId,
      keep_former_as_admin: keepFormerAsAdmin,
    });
}

export async function deleteProject(session: AuthSession, projectId: string): Promise<void> {
  await apiClient(session).delete(`/projects/${segment(projectId)}`);
}

export async function removeProjectMember(session: AuthSession, projectId: string, principalId: string): Promise<void> {
  await apiClient(session).delete(`/projects/${segment(projectId)}/members/${segment(principalId)}`);
}

export function fetchProjectKnowledgeSpaces(session: AuthSession, projectId: string): Promise<Array<{ space_id: string; name: string; visibility?: string }>> {
  return apiClient(session).get(`/knowledge/projects/${segment(projectId)}/spaces`);
}

export async function bindProjectKnowledgeSpace(session: AuthSession, projectId: string, spaceId: string): Promise<void> {
  await apiClient(session).put(`/knowledge/projects/${segment(projectId)}/spaces/${segment(spaceId)}`);
}

export async function unbindProjectKnowledgeSpace(session: AuthSession, projectId: string, spaceId: string): Promise<void> {
  await apiClient(session).delete(`/knowledge/projects/${segment(projectId)}/spaces/${segment(spaceId)}`);
}
