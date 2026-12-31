import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { workflowsApi, type AuthSession, type WorkflowItem, type WorkflowListItem } from "@/lib/api";
import { HttpError } from "@/lib/api/transport";

export function useWorkflowDeletion(session: AuthSession, setError: (error: string | null) => void) {
  const modal = useModalHost();
  const client = useQueryClient();
  const confirmation = useRef<AbortController | null>(null);
  useEffect(() => () => confirmation.current?.abort(), []);

  const deletion = useMutation({
    mutationFn: (workflow: WorkflowItem) =>
      workflowsApi(session).delete(workflow.workflow_id, workflow.updated_at),
    onSuccess: async (_, { workflow_id }) => {
      const { tenantId, principalId } = session;
      const lists = ["workflows", "workflows-list-all", "workflows-subworkflow-picker"];
      await Promise.all(lists.map(async kind => {
        const queryKey = [kind, tenantId, principalId];
        await client.cancelQueries({ queryKey });
        client.setQueriesData<WorkflowListItem[]>({ queryKey }, rows =>
          rows?.filter(row => row.workflow_id !== workflow_id),
        );
      }));
      client.removeQueries({
        predicate: ({ queryKey: [kind, tenant, id, principal], state }) => {
          if (tenant !== tenantId || principal !== principalId) return false;
          if (kind === "workflow-run-detail" || kind === "workflow-run-approvals") {
            const record = Array.isArray(state.data) ? state.data[0] : state.data;
            return record?.workflow_id === workflow_id;
          }
          return id === workflow_id && (
            kind === "workflow" || (typeof kind === "string" && kind.startsWith("workflow-"))
          );
        },
      });
      void client.invalidateQueries({ queryKey: ["attention", tenantId, principalId] });
    },
    onError: error => {
      if (!(error instanceof HttpError)) return setError("删除工作流失败，请稍后重试。");
      if (error.status === 403) return setError("当前账号无权删除该工作流。");
      if (error.status === 404) return setError("工作流不存在或已被删除，请刷新列表。");
      setError(error.message);
    },
  });

  async function requestDelete(workflow: WorkflowItem, onDeleted: () => void) {
    if (workflow.can_delete !== true || confirmation.current || deletion.isPending) return;
    confirmation.current = new AbortController();
    const confirmed = await modal.confirm({
      title: "删除工作流？",
      description: `将永久删除「${workflow.name}」及其所有版本、定时任务、接入配置和运行记录，无法恢复。` +
        (workflow.archived ? "" : "如需保留记录，请改用归档。"),
      action: "永久删除",
      destructive: true,
    }, confirmation.current.signal);
    confirmation.current = null;
    if (!confirmed) return;
    setError(null);
    deletion.mutate(workflow, { onSuccess: onDeleted });
  }

  return {
    requestDelete,
    deletingId: deletion.isPending ? deletion.variables.workflow_id : null,
    deletedId: deletion.isSuccess ? deletion.variables.workflow_id : null,
  };
}
