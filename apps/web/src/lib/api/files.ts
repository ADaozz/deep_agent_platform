import { type AuthSession, apiClient, authHeaders, request, segment } from "./transport";

export interface LibraryFile {
  file_id: string;
  workspace_id: string;
  project_id?: string | null;
  filename: string;
  content_type: string;
  size_bytes: number;
  source: string;
  created_at: string;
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

export async function uploadLibraryFile(session: AuthSession, file: File, signal?: AbortSignal): Promise<LibraryFile> {
  const form = new FormData();
  form.append("workspace_id", session.workspaceId);
  form.append("file", file);
  return apiClient(session).post("/files/uploads", form, signal);
}

export function libraryQueryKey(session: AuthSession | null) {
  return ["library", session?.tenantId, session?.principalId, session?.workspaceId] as const;
}

export function fetchLibraryFiles(session: AuthSession, query = "", limit = 500): Promise<LibraryFile[]> {
  return apiClient(session).get("/files", { workspace_id: session.workspaceId, q: query.trim(), limit });
}

export function deleteLibraryFile(session: AuthSession, fileId: string): Promise<void> {
  return apiClient(session).delete(`/files/${segment(fileId)}`);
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
  return apiClient(session).get(`/files/${segment(fileId)}/chunks`);
}

export interface SpreadsheetPreview {
  file_id: string;
  filename: string;
  sheets: Array<{ name: string; rows: string[][] }>;
}

export function fetchSpreadsheetPreview(session: AuthSession, fileId: string, signal?: AbortSignal): Promise<SpreadsheetPreview> {
  return apiClient(session).get(`/files/${segment(fileId)}/spreadsheet`, undefined, signal);
}

export function fetchArtifacts(session: AuthSession, conversationId: string): Promise<ArtifactItem[]> {
  return apiClient(session).get("/artifacts", { conversation_id: conversationId });
}

export function fetchArtifactDetail(session: AuthSession, artifactId: string): Promise<ArtifactDetail> {
  return apiClient(session).get(`/artifacts/${segment(artifactId)}`);
}

export async function fetchAuthorizedFile(session: AuthSession, url: string, signal?: AbortSignal) {
  const target = new URL(url, window.location.href);
  if (target.origin !== window.location.origin || !target.pathname.startsWith("/api/v1/")) {
    throw new Error("无效的文件地址");
  }
  return request(target.pathname + target.search, { headers: authHeaders(session), redirect: "error", signal });
}

export async function fetchAuthorizedBlob(session: AuthSession, url: string, signal?: AbortSignal) {
  const response = await fetchAuthorizedFile(session, url, signal);
  return { blob: await response.blob(), contentType: response.headers.get("content-type") || "application/octet-stream" };
}
