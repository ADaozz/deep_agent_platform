import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { fetchBranchRuns, fetchConversation, type AuthSession, type ConversationItem } from "@/lib/api";
import { HttpError } from "@/lib/api/transport";
import { emptyRun, useWorkspaceStore } from "@/lib/store";

export const unavailableConversation = "会话不可用或已失去访问权限";

export function useConversationDetail(
  session: AuthSession | null,
  id: string | null,
  branchId: string | null,
  disconnect?: (branchId: string) => void,
) {
  const client = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ["conversation-detail", session?.tenantId, session?.principalId, id],
    queryFn: async () => {
      try {
        return await fetchConversation(session!, id!);
      } catch (err) {
        // A failed refetch normally leaves the previous private data in the query.
        if (err instanceof HttpError && [403, 404, 410].includes(err.status)) return null;
        throw err;
      }
    },
    enabled: !!session && !!id,
    refetchInterval: q => {
      const item = q.state.data;
      if (!item || item.manager_kind !== "group_agent") return false;
      return ["running", "waiting", "queued"].includes(item.session_status ?? "") ? 2500 : 6000;
    },
  });
  const previous = useRef<ConversationItem | null>(null);
  useEffect(() => {
    if (!session || !id) return;
    if (data) {
      previous.current = data;
      return;
    }
    if (data !== null) return;
    const old = previous.current?.conversation_id === id ? previous.current : null;
    const branches = new Set([branchId, old?.default_branch_id, ...(old?.branches?.map(b => b.branch_id) ?? [])]);
    for (const branch of branches) {
      if (!branch) continue;
      disconnect?.(branch);
      const { runs, patchRun } = useWorkspaceStore.getState();
      const rid = runs[branch]?.activeRunId;
      if (rid) patchRun(branch, rid, () => emptyRun);
      client.removeQueries({ queryKey: ["messages", branch] });
    }
    client.removeQueries({ queryKey: ["artifacts", id] });
    client.removeQueries({ queryKey: ["graph", session.tenantId, id] });
    client.setQueriesData<ConversationItem[]>({ queryKey: ["conversations", session.tenantId, session.principalId] },
      rows => rows?.filter(c => c.conversation_id !== id));
    previous.current = null;
  }, [client, data, disconnect, session, id, branchId]);
  const denied = data === null || (!!data && (data.conversation_id !== id ||
    (!!branchId && !!data.branches?.length && !data.branches.some(b => b.branch_id === branchId))));
  return { detail: denied ? undefined : data ?? undefined, denied, error };
}

const streaming = new Set(["QUEUED", "PREPARING", "RECOVERING", "RUNNING"]);
const suspended = new Set(["WAITING_INPUT", "WAITING_APPROVAL", "PAUSED"]);

/** Restore a branch in either pane. Never replace a newer local run with an older fetch response. */
export function useBranchRunRecovery(
  session: AuthSession | null,
  detail: ConversationItem | undefined,
  branchId: string | null,
  subscribe: (runId: string, branchId: string, conversationId: string) => void,
  disconnect?: (branchId: string) => void,
) {
  const client = useQueryClient();
  const conversationId = detail?.conversation_id;
  const head = detail?.default_branch_id === branchId ? detail.latest_run_id : undefined;
  const last = useRef<{ branch: string; id: string; status: string } | null>(null);
  useEffect(() => {
    if (!session || !branchId || !conversationId) return;
    let disposed = false;
    const initial = useWorkspaceStore.getState().runs[branchId]?.activeRunId;
    void fetchBranchRuns(session, branchId).then(([latest]) => {
      if (disposed || !latest || (head && head !== latest.run_id)) return;
      const { runs, patchRun, beginRun } = useWorkspaceStore.getState();
      const current = runs[branchId];
      if (current?.activeRunId !== initial && current?.activeRunId !== latest.run_id) return;
      const changed = last.current?.branch === branchId &&
        (last.current.id !== latest.run_id || last.current.status !== latest.status);
      last.current = { branch: branchId, id: latest.run_id, status: latest.status };
      const live = streaming.has(latest.status);
      if (changed || (current?.activeRunId && current.activeRunId !== latest.run_id)) {
        void client.invalidateQueries({ queryKey: ["messages", branchId] });
        void client.invalidateQueries({ queryKey: ["artifacts", conversationId] });
      }
      if (!live) disconnect?.(branchId);
      if (live || suspended.has(latest.status) || latest.status === "FAILED") {
        beginRun(branchId, latest.run_id);
        patchRun(branchId, latest.run_id, () => ({
          activeRunStatus: latest.status,
          pendingInteraction: suspended.has(latest.status) ? latest.pending_interaction ?? null : null,
          errorMessage: latest.status === "FAILED" ? latest.error_message ?? "任务未完成，请先核实已执行的操作。" : null,
          retrying: false,
        }));
        if (live) subscribe(latest.run_id, branchId, conversationId);
      } else if (current?.activeRunId) {
        patchRun(branchId, current.activeRunId, () => emptyRun);
      }
    }).catch(() => {});
    return () => { disposed = true; };
  }, [branchId, conversationId, client, detail?.session_status, detail?.latest_run_status, disconnect, head, session, subscribe]);
}
