import { type AuthSession, apiClient, segment } from "./transport";
import { type MemoryPolicyPayload } from "./memory";
import type { BranchItem } from "./branches";
import { type TokenUsage } from "./trace";

export type ManagedSessionStatus =
  | "queued"
  | "idle"
  | "running"
  | "waiting"
  | "paused"
  | "completed"
  | "cancelled"
  | "failed";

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
  manager_kind?: "user" | "group_agent";
  manager_group_id?: string | null;
  manager_agent_id?: string | null;
  coordinator_agent_id?: string | null;
  coordinator_name?: string | null;
  task_id?: string | null;
  source_message_id?: string | null;
  group_name?: string | null;
  agent_name?: string | null;
  agent_avatar?: string | null;
  control_owner?: "user" | "agent";
  control_principal_id?: string | null;
  control_version?: number;
  trigger_source?: "user" | "group_message" | "group_agent" | "schedule" | "workflow";
  session_status?: ManagedSessionStatus;
  latest_run_id?: string | null;
  latest_run_status?: string | null;
  execution_status?: string | null;
  branches?: BranchItem[];
  last_summary?: string;
  execution_policy?: Record<string, unknown>;
  updated_at?: string;
}

export interface MessageAttachment {
  file_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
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

export type PendingInteraction =
  | { kind: "human_input"; prompt?: HumanInputPrompt }
  | { kind: "connector_auth"; installation_id: string; interaction_id: string };

export function connectorAuthInteraction(payload: Record<string, unknown>): PendingInteraction | null {
  const value = payload.pending_interaction ?? (payload.kind ? payload : payload.prompt);
  if (!value || typeof value !== "object" || !("kind" in value) || value.kind !== "connector_auth"
    || !("installation_id" in value) || typeof value.installation_id !== "string"
    || !("interaction_id" in value) || typeof value.interaction_id !== "string") return null;
  return { kind: value.kind, installation_id: value.installation_id, interaction_id: value.interaction_id };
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

export function fetchConversations(session: AuthSession): Promise<ConversationItem[]> {
  return apiClient(session).get("/conversations", {
    workspace_id: session.workspaceId,
    include_managed: true,
    limit: 100,
  });
}

export function fetchConversation(session: AuthSession, conversationId: string): Promise<ConversationItem> {
  return apiClient(session).get(`/conversations/${segment(conversationId)}`);
}

export function takeoverConversation(
  session: AuthSession,
  conversationId: string,
  expectedVersion: number,
): Promise<ConversationItem> {
  return apiClient(session).post(
    `/conversations/${segment(conversationId)}/takeover`,
    { expected_version: expectedVersion },
  );
}

export function redelegateConversation(
  session: AuthSession,
  conversationId: string,
  expectedVersion: number,
): Promise<ConversationItem> {
  return apiClient(session).post(
    `/conversations/${segment(conversationId)}/redelegate`,
    { expected_version: expectedVersion },
  );
}

export function createConversation(
  session: AuthSession,
  params: { title?: string; model_id?: string; permission_mode?: string; project_id?: string | null; memory_policy?: MemoryPolicyPayload },
): Promise<ConversationItem> {
  return apiClient(session).post("/conversations", {
      workspace_id: session.workspaceId,
      title: params.title ?? "New Conversation",
      model_id: params.model_id ?? "default",
      permission_mode: "allow",
      ...(params.project_id ? { project_id: params.project_id } : {}),
      ...(params.memory_policy ? { memory_policy: params.memory_policy } : {}),
    });
}

export function updateConversation(
  session: AuthSession,
  conversationId: string,
  patch: { title?: string; project_id?: string | null; status?: "active" | "archived" },
): Promise<ConversationItem> {
  return apiClient(session).patch(`/conversations/${segment(conversationId)}`, patch);
}

export async function deleteConversation(session: AuthSession, conversationId: string): Promise<void> {
  await apiClient(session).delete(`/conversations/${segment(conversationId)}`);
}

export function updateConversationMemoryPolicy(
  session: AuthSession,
  conversationId: string,
  policy: MemoryPolicyPayload,
): Promise<{ conversation_id: string; memory_policy: MemoryPolicyPayload }> {
  return apiClient(session).patch(`/conversations/${segment(conversationId)}/memory-policy`, {
      global_read: policy.global_read,
      global_write: policy.global_write,
      archive_recall: policy.archive_recall,
      project_memory: policy.project_memory,
    });
}

export function fetchMessages(session: AuthSession, branchId: string): Promise<MessageItem[]> {
  return apiClient(session).get(`/branches/${segment(branchId)}/messages`);
}

export function fetchBranchRuns(session: AuthSession, branchId: string): Promise<RunItem[]> {
  return apiClient(session).get(`/branches/${segment(branchId)}/runs`);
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
    idempotency_key?: string;
    expected_version?: number;
  },
): Promise<RunItem> {
  return apiClient(session).post(`/branches/${segment(branchId)}/runs`, body);
}

export function sendRunCommand(
  session: AuthSession,
  runId: string,
  command_type: string,
  payload: Record<string, unknown> = {},
  expectedVersion?: number,
  idempotencyKey?: string,
): Promise<{ command_id: string; status: string }> {
  const idempotency_key =
    idempotencyKey ?? `${command_type}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return apiClient(session).post(`/runs/${segment(runId)}/commands`, { command_type, idempotency_key, payload, expected_version: expectedVersion });
}

export type RetryRunResponse = RunItem & {
  resume_after_sequence?: number;
};

/** Reopen a failed run in-place for checkpoint resume or prompt retry without duplicating user turns. */
export function retryRun(
  session: AuthSession,
  runId: string,
  expectedVersion?: number,
  idempotencyKey?: string,
): Promise<RetryRunResponse> {
  const idempotency_key =
    idempotencyKey ?? `retry-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return apiClient(session).post(`/runs/${segment(runId)}/retry`, { idempotency_key, expected_version: expectedVersion });
}

/** Submit structured input; secret fields travel separately and are never written to run commands. */
export function submitHumanInput(
  session: AuthSession,
  runId: string,
  values: Record<string, unknown>,
  secrets?: Record<string, string>,
  expectedVersion?: number,
): Promise<{ run_id: string; status: string }> {
  return apiClient(session).post(`/runs/${segment(runId)}/human-input`, {
    values, expected_version: expectedVersion, ...(secrets && Object.keys(secrets).length ? { secrets } : {}),
  });
}
