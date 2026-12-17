import { type AuthSession, apiClient, segment } from "./transport";
import { type MessageItem } from "./conversations";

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
  const detail = await apiClient(session).get<{ branches: BranchItem[] }>(`/conversations/${segment(conversationId)}`);
  return detail.branches;
}

export function forkBranch(session: AuthSession, branchId: string, nodeId: string, name: string) {
  return apiClient(session).post<{ branch_id: string; name: string }>(`/branches/${segment(branchId)}/forks`, { node_id: nodeId, name });
}

export function updateBranch(session: AuthSession, branchId: string, changes: { name?: string; archived?: boolean }) {
  return apiClient(session).patch<Pick<BranchItem, "branch_id" | "name" | "archived">>(`/branches/${segment(branchId)}`, changes);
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
  return apiClient(session).post<BranchComparison>(`/branches/${segment(target)}/references/prepare`, { branches });
}

export function commitReferences(session: AuthSession, target: string, revision: BranchComparison["revision"]) {
  return apiClient(session).post<{ node_id: string }>(`/branches/${segment(target)}/references/commit`, revision);
}

export interface GraphMessage {
  node_id: string;
  parent_node_id: string | null;
  branch_id: string;
  role: MessageItem["role"];
  references: Record<string, string>;
  preview: string;
  created_at?: string | null;
}

export function fetchGraph(session: AuthSession, conversation: string, signal?: AbortSignal) {
  return apiClient(session).get<GraphMessage[]>(`/conversations/${segment(conversation)}/graph`, undefined, signal);
}
