import { type AuthSession, apiClient, segment } from "./transport";

export interface KnowledgeSpace {
  space_id: string;
  name: string;
  visibility?: "personal" | "project" | "tenant";
  project_id?: string | null;
}

export interface IndexedDocument {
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

export function knowledgeApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    sources: (run: string) => http.get<(Evidence & { key: string })[]>(`/knowledge/runs/${segment(run)}/sources`),
    spaces: () => http.get<KnowledgeSpace[]>("/knowledge/spaces"),
    listSpaces: (projectId?: string | null) =>
      http.get<KnowledgeSpace[]>("/knowledge/spaces", { project_id: projectId }),
    create: (
      name: string,
      opts?: { visibility?: "personal" | "project" | "tenant"; project_id?: string | null },
    ) =>
      http.post<KnowledgeSpace>("/knowledge/spaces", {
        name,
        ...(opts?.visibility ? { visibility: opts.visibility } : {}),
        ...(opts?.project_id ? { project_id: opts.project_id } : {}),
      }),
    documents: (id: string) => http.get<IndexedDocument[]>(`/knowledge/spaces/${segment(id)}/files`),
    retry: (id: string, file: string) => http.post<unknown>(`/knowledge/spaces/${segment(id)}/files/${segment(file)}/index`),
    include: (id: string, file: string) => http.put<void>(`/knowledge/spaces/${segment(id)}/files/${segment(file)}`),
    remove: (id: string, file: string) => http.delete<void>(`/knowledge/spaces/${segment(id)}/files/${segment(file)}`),
    upload: (id: string, file: File) => {
      const body = new FormData();
      body.append("workspace_id", session.workspaceId);
      body.append("file", file);
      return http.post(`/knowledge/spaces/${segment(id)}/uploads`, body);
    },
    ask: (space_id: string, question: string) => http.post<KnowledgeAnswer>("/knowledge/ask", { space_id, question }),
    download: async (hit: Evidence) => {
      const response = await http.raw(`/files/${segment(hit.file_id)}/content`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = hit.filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    },
  };
}
