import { type AuthSession, apiClient, segment } from "./transport";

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
  source_type?: string | null;
  source_ref?: string | null;
  file_count?: number | null;
  size_bytes?: number | null;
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
  const http = apiClient(session);
  return {
    list: (params?: { scope?: "builtin" | "personal" | "project" | "organization"; project_id?: string | null }) =>
      http.get<SkillItem[]>("/skills", { scope: params?.scope, project_id: params?.project_id }),
    upload: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      files: Record<string, string>;
      source_ref?: string;
    }) => http.post<{ skill: SkillItem; version: SkillVersionItem }>("/skills", body),
    importZip: (file: File, scope: "personal" | "project" | "organization", projectId?: string | null) => {
      const form = new FormData();
      form.append("file", file);
      form.append("scope", scope);
      if (projectId) form.append("project_id", projectId);
      return http.post<{ skill: SkillItem; version: SkillVersionItem }>("/skills/import/zip", form);
    },
    importGit: (body: {
      scope: "personal" | "project" | "organization";
      project_id?: string | null;
      repo_url: string;
      ref: string;
      subpath?: string;
    }) =>
      http.post<{ skill: SkillItem; version: SkillVersionItem }>("/skills/import/git", body),
    versions: (skillId: string) => http.get<SkillVersionItem[]>(`/skills/${segment(skillId)}/versions`),
    update: (skillId: string, body: { enabled?: boolean; active_version?: string }) => http.patch<SkillItem>(`/skills/${segment(skillId)}`, body),
    remove: (skillId: string) => http.delete<void>(`/skills/${segment(skillId)}`),
    test: (skillId: string, versionSha256?: string) =>
      http.post<{ ok: boolean; readable: boolean; read_only_enforced: boolean; mount_path: string }>(`/skills/${segment(skillId)}/test`, { version_sha256: versionSha256 ?? null }),
  };
}
