/** Typed API client & SSE PresentationEvent stream consumer with Last-Event-ID reconnect. */

export interface AuthSession {
  token: string;
  principalId: string;
  email: string;
  displayName: string;
  tenantId: string;
  workspaceId: string;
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
  memory_policy?: MemoryPolicyPayload;
  updated_at?: string;
}

export interface MessageAttachment {
  file_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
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
  conversation_id?: string;
  conversation_title?: string;
  branch_id?: string;
  branch_name?: string;
  run_id?: string;
  installation_id?: string;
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
  kind: "approval" | "human_input";
  pending_tool_calls?: PendingToolCall[];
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

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const body = await resp.text().catch(() => "");
    throw new Error(body || `Request failed (${resp.status})`);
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
    memberships: Array<{ tenant_id: string; role: string }>;
  }>(`${API_BASE}/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  let tenantId = me.memberships[0]?.tenant_id;
  let workspaceId = "";

  if (!tenantId) {
    const slug = `ws-${me.principal_id.slice(-8).toLowerCase()}`;
    const created = await jsonRequest<{ tenant_id: string; personal_workspace_id: string }>(`${API_BASE}/tenants`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ name: `${me.display_name} Workspace`, slug }),
    });
    tenantId = created.tenant_id;
    workspaceId = created.personal_workspace_id;
  } else {
    const workspaces = await jsonRequest<Array<{ workspace_id: string; kind: string }>>(`${API_BASE}/workspaces`, {
      headers: { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenantId },
    });
    workspaceId = workspaces.find((w) => w.kind === "personal")?.workspace_id ?? workspaces[0]?.workspace_id ?? "";
  }

  return {
    token,
    principalId: me.principal_id,
    email: me.email,
    displayName: me.display_name,
    tenantId,
    workspaceId,
  };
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
  params: { title?: string; model_id?: string; permission_mode?: string; memory_policy?: MemoryPolicyPayload },
): Promise<ConversationItem> {
  return jsonRequest<ConversationItem>(`${API_BASE}/conversations`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({
      workspace_id: session.workspaceId,
      title: params.title ?? "New Conversation",
      model_id: params.model_id ?? "default",
      permission_mode: params.permission_mode ?? "ask",
      ...(params.memory_policy ? { memory_policy: params.memory_policy } : {}),
    }),
  });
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

export function submitApprovalDecisions(
  session: AuthSession,
  runId: string,
  decisions: Array<{ tool_call_id: string; decision: "approve" | "reject"; message?: string }>,
): Promise<{ command_id: string; status: string }> {
  const idempotency_key = `approval-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return jsonRequest(`${API_BASE}/approvals/${runId}/decisions`, {
    method: "POST",
    headers: { ...authHeaders(session), "Content-Type": "application/json" },
    body: JSON.stringify({ idempotency_key, decisions }),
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

export interface RunTraceStep {
  kind: "step";
  sequence: number;
  summary: string;
  phase: string;
  active: boolean;
}

export interface RunTraceThinking {
  kind: "thinking";
  round: number;
  sequence: number;
  text: string;
  active: boolean;
}

export type RunTraceItem = RunTraceStep | RunTraceThinking;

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
    const idx = items.findIndex((item) => item.kind === "thinking" && item.round === round);
    if (idx === -1) {
      if (!text && !didReset) return items;
      const created: RunTraceThinking = {
        kind: "thinking",
        round,
        sequence: evt.sequence,
        text,
        active: !done,
      };
      return [...items, created].slice(-60);
    }
    const existing = items[idx] as RunTraceThinking;
    const nextText = didReset ? text : existing.text + text;
    const nextActive = done ? false : text ? true : existing.active;
    if (nextText === existing.text && nextActive === existing.active) return items;
    const copy = items.slice();
    copy[idx] = { ...existing, text: nextText, active: nextActive };
    return copy;
  }

  if (evt.event_type === "ActivitySummaryUpdated") {
    const summary = String(evt.payload.summary ?? "").trim();
    if (!summary) return items;
    const phase = String(evt.payload.phase ?? "");
    const active = Boolean(evt.payload.active);
    const copy = items.map((item) => ({ ...item }));
    if (!active) {
      for (let i = copy.length - 1; i >= 0; i -= 1) {
        const prev = copy[i];
        if (prev.kind === "step" && prev.phase === phase && prev.active) {
          prev.summary = summary;
          prev.active = false;
          return copy;
        }
      }
    }
    const tail = copy.at(-1);
    if (tail && tail.kind === "step" && tail.summary === summary) {
      tail.active = active;
      return copy;
    }
    copy.push({ kind: "step", sequence: evt.sequence, summary, phase, active });
    return copy.slice(-60);
  }

  return items;
}

/** Fetch chronological Level-1 trace items (steps + collapsible thinking) without MessageDeltas. */
export async function fetchRunTrace(session: AuthSession, runId: string): Promise<RunTraceItem[]> {
  const data = await jsonRequest<{ items?: RunTraceItem[] }>(`${API_BASE}/runs/${runId}/trace`, {
    headers: authHeaders(session),
  });
  return Array.isArray(data.items) ? data.items : [];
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

export interface KnowledgeSpace { space_id: string; name: string }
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
    spaces: () => jsonRequest<KnowledgeSpace[]>(root + "/spaces", { headers }),
    create: (name: string) => post<KnowledgeSpace>("/spaces", { name }),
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
  credential_type: "api_key" | "oauth_token" | "service_account" | "webhook_secret";
  scope: "personal" | "organization" | "project";
  project_id: string | null;
  is_revoked: boolean;
  version?: number;
  rotated_at?: string | null;
  created_at?: string;
}

export function credentialsApi(session: AuthSession) {
  const headers = authHeaders(session);
  const root = `${API_BASE}/credentials`;
  return {
    list: () => jsonRequest<CredentialItem[]>(root, { headers }),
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
      jsonRequest<void>(`${root}/${credentialId}`, { method: "DELETE", headers }),
  };
}

export interface SkillItem {
  skill_id: string;
  scope: "builtin" | "personal" | "organization";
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
    list: () => jsonRequest<SkillItem[]>(root, { headers }),
    upload: (body: { scope: "personal" | "organization"; files: Record<string, string>; source_ref?: string }) =>
      jsonRequest<{ skill: SkillItem; version: SkillVersionItem }>(root, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    importZip: (file: File, scope: "personal" | "organization") => {
      const form = new FormData();
      form.append("file", file);
      form.append("scope", scope);
      return jsonRequest<{ skill: SkillItem; version: SkillVersionItem }>(`${root}/import/zip`, {
        method: "POST",
        headers,
        body: form,
      });
    },
    importGit: (body: { scope: "personal" | "organization"; repo_url: string; ref: string; subpath?: string }) =>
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
  scope: "personal" | "organization";
  slug: string;
  display_name: string;
  description: string;
  transport: "streamable_http" | "stdio";
  endpoint_url: string | null;
  stdio_command: string | null;
  stdio_args: string[];
  stdio_env_allowlist: string[];
  auth_type: "none" | "api_key" | "bearer" | "oauth";
  api_key_header: string;
  oauth_config: Record<string, unknown>;
  enabled: boolean;
}

export interface ConnectorInstallationItem {
  installation_id: string;
  definition_id: string;
  scope: "personal" | "organization";
  project_id: string | null;
  auth_mode: "none" | "personal_secret" | "member_personal" | "member_oauth" | "org_service_identity";
  service_credential_id: string | null;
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
      scope: "personal" | "organization";
      slug: string;
      display_name: string;
      description?: string;
      transport: "streamable_http" | "stdio";
      endpoint_url?: string | null;
      stdio_command?: string | null;
      stdio_args?: string[];
      stdio_env_allowlist?: string[];
      auth_type: "none" | "api_key" | "bearer" | "oauth";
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
      scope: "personal" | "organization";
      project_id?: string | null;
      auth_mode?: ConnectorInstallationItem["auth_mode"];
      service_credential_id?: string | null;
    }) =>
      jsonRequest<ConnectorInstallationItem>(`${root}/installations`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    updateInstallation: (installationId: string, body: { enabled?: boolean }) =>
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
  };
}
