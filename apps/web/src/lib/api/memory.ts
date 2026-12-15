import { type AuthSession, apiClient, segment } from "./transport";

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

export function memoryApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (q = "") =>
      http.get<MemoryItem[]>("/memories", { q: q.trim() }),
    upsert: (body: {
      scope?: "global" | "project";
      kind: MemoryItem["kind"];
      memory_key: string;
      content: string;
      project_id?: string | null;
    }) => http.post<MemoryItem & { outcome: string }>("/memories", body),
    edit: (memoryId: string, content: string) => http.patch<MemoryItem>(`/memories/${segment(memoryId)}`, { content }),
    remove: (memoryId: string) => http.delete<void>(`/memories/${segment(memoryId)}`),
  };
}
