import { backoff, eventData } from "./events";
import { API_BASE, type AuthSession, HttpError, apiClient, segment } from "./transport";

export type AttentionType =
  | "human_approval"
  | "human_choice"
  | "human_input"
  | "secure_input"
  | "connector_auth"
  | "execution_failed";

export type AttentionSeverity = "critical" | "high" | "normal";
export type LegacyAttentionKind = "run_failed" | "human_input" | "approval" | "connector_auth";

export interface AttentionItem {
  id?: string;
  item_id: string;
  dedup_key?: string;
  kind: LegacyAttentionKind;
  type?: AttentionType;
  reason_code?: string;
  title?: string;
  description?: string;
  summary: string;
  severity?: AttentionSeverity;
  status?: "open" | "resolved" | "dismissed";
  version?: number;
  tenant_id?: string;
  org_id?: string | null;
  org_name?: string | null;
  is_personal?: boolean;
  project_id?: string | null;
  project_name?: string | null;
  group_id?: string | null;
  group_name?: string | null;
  agent_id?: string | null;
  agent_name?: string | null;
  session_id?: string | null;
  session_title?: string | null;
  conversation_id?: string;
  conversation_title?: string;
  branch_id?: string;
  branch_name?: string;
  run_id?: string;
  installation_id?: string;
  workflow_id?: string;
  workflow_name?: string | null;
  workflow_run_id?: string;
  node_id?: string | null;
  node_title?: string | null;
  interaction_id?: string | null;
  assignee_id?: string | null;
  assignee_name?: string | null;
  visibility_scope?: "assignee" | "group" | "workflow_reviewers";
  dismissible: boolean;
  created_at?: string;
  updated_at: string;
  resolved_at?: string | null;
}

export interface DeliverablePreview {
  artifact_id: string;
  filename: string;
  content_type: string;
  created_at: string;
}

export interface GroupActivitySummary {
  group_id: string;
  group_name: string;
  org_id: string;
  org_name?: string | null;
  project_id?: string | null;
  project_name?: string | null;
  session_run_count: number;
  workflow_run_count: number;
  active_agent_count: number;
  new_file_count: number;
  recent_deliverables: DeliverablePreview[];
  latest_sender_name?: string | null;
  latest_message_excerpt?: string | null;
  last_activity_at?: string | null;
}

export interface StandaloneActivityItem {
  kind: "session" | "workflow" | "deliverable";
  id: string;
  title: string;
  org_name?: string | null;
  project_id?: string | null;
  project_name?: string | null;
  status: string;
  updated_at: string;
  conversation_id?: string | null;
  branch_id?: string | null;
  workflow_id?: string | null;
  workflow_run_id?: string | null;
}

export interface ActivityOverview {
  window_hours: number;
  active_group_count: number;
  session_run_count: number;
  workflow_run_count: number;
  new_deliverable_count: number;
  generated_at: string;
  groups: GroupActivitySummary[];
  recent_items: StandaloneActivityItem[];
}

export interface AttentionStreamEvent {
  event_type:
    | "attention.snapshot"
    | "attention.created"
    | "attention.updated"
    | "attention.resolved"
    | "attention.transferred"
    | "attention.reconcile"
    | "activity.invalidated";
  items?: AttentionItem[];
  count?: number;
  item?: AttentionItem;
  item_id?: string;
  timestamp?: string;
}

export async function fetchAttention(session: AuthSession): Promise<AttentionItem[]> {
  return apiClient(session).get("/attention");
}

export async function fetchAttentionItems(
  session: AuthSession,
): Promise<{ items: AttentionItem[]; count: number; synced_at: string }> {
  return apiClient(session).get("/attention/items");
}

export async function fetchAttentionCount(
  session: AuthSession,
): Promise<{ count: number; synced_at: string }> {
  return apiClient(session).get("/attention/count");
}

export async function fetchAttentionActivity(
  session: AuthSession,
  hours = 24,
): Promise<ActivityOverview> {
  return apiClient(session).get(`/attention/activity?hours=${encodeURIComponent(hours)}`);
}

export async function dismissAttention(session: AuthSession, itemId: string): Promise<void> {
  if (itemId.startsWith("att_")) {
    await apiClient(session).post(`/attention/items/${segment(itemId)}/dismiss`);
    return;
  }
  const encodedPath = itemId
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
  const response = await fetch(`${API_BASE}/attention/${encodedPath}/dismiss`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${session.token}`,
      "X-Tenant-Id": session.tenantId,
    },
  });
  if (!response.ok) {
    throw new HttpError(response.status, await response.text());
  }
}

export async function transferAttention(
  session: AuthSession,
  itemId: string,
  assigneeId: string,
): Promise<AttentionItem> {
  return apiClient(session).post(`/attention/items/${segment(itemId)}/transfer`, {
    assignee_id: assigneeId,
  });
}

export function subscribeAttentionEvents(
  session: AuthSession,
  onEvent: (event: AttentionStreamEvent) => void,
  signal: AbortSignal,
): void {
  if (signal.aborted) return;
  void (async () => {
    let failures = 0;
    while (!signal.aborted) {
      let sawData = false;
      try {
        for await (const raw of eventData(session, "/attention/events", signal)) {
          if (signal.aborted) return;
          sawData = true;
          failures = 0;
          try {
            const parsed = JSON.parse(raw) as AttentionStreamEvent;
            if (parsed?.event_type) onEvent(parsed);
          } catch {
            // Ignore malformed keepalive frames
          }
        }
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof HttpError && !error.retryable) return;
        failures += 1;
      }
      if (!sawData) failures += 1;
      if (signal.aborted) return;
      await backoff(signal, Math.min(20_000, 800 * Math.pow(2, Math.min(failures, 4))));
    }
  })().catch(() => {
    /* React Query polling fallback remains active if SSE stream closes */
  });
}
