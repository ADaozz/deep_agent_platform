import { type AuthSession, apiClient, segment } from "./transport";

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
  return apiClient(session).get("/attention");
}

export async function dismissAttention(session: AuthSession, itemId: string): Promise<void> {
  await apiClient(session).post(`/attention/${segment(itemId)}/dismiss`);
}
