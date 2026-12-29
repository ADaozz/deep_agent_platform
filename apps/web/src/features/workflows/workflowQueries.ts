import { useQuery } from "@tanstack/react-query";
import { fetchModels, fetchTenantMembers, knowledgeApi, workflowsApi, type AuthSession } from "@/lib/api";

export function workflowQueries(session: AuthSession, workflowId: string) {
  const { tenantId, principalId } = session;
  const key = (kind: string) => [kind, tenantId, workflowId, principalId] as const;
  const api = workflowsApi(session);
  return {
    detail: { queryKey: key("workflow"), queryFn: () => api.get(workflowId), retry: false },
    runs: (limit: number) => ({
      queryKey: [...key("workflow-runs"), limit] as const,
      queryFn: () => api.listRuns(workflowId, limit),
    }),
    runDetail: (runId: string) => ({
      queryKey: ["workflow-run-detail", tenantId, runId, principalId] as const,
      queryFn: () => api.getRun(runId),
    }),
    schedules: { queryKey: key("workflow-schedules"), queryFn: () => api.listSchedules(workflowId) },
    tools: { queryKey: key("workflow-inspector-tools"), queryFn: () => api.tools(workflowId), staleTime: 30_000, retry: false },
  };
}

export function useWorkflowCatalog(session: AuthSession, hasLlm: boolean, hasKnowledge: boolean) {
  const scope = [session.tenantId, session.principalId, session.workspaceId];
  const options = { staleTime: 60_000, retry: false };
  const { data: models } = useQuery({
    ...options, enabled: hasLlm,
    queryKey: ["workflow-inspector-models", ...scope],
    queryFn: () => fetchModels(session),
  });
  const { data: knowledgeSpaces } = useQuery({
    ...options, enabled: hasKnowledge,
    queryKey: ["workflow-inspector-spaces", ...scope],
    queryFn: () => knowledgeApi(session).spaces(),
  });
  return { models, knowledgeSpaces };
}

export function useTenantMembers(session: AuthSession, enabled = true) {
  return useQuery({
    queryKey: ["workflow-tenant-members", session.tenantId, session.principalId],
    queryFn: () => fetchTenantMembers(session).catch(() => []),
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}
