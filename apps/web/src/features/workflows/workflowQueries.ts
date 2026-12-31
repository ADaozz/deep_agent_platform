import { useQuery } from "@tanstack/react-query";
import {
  fetchModels,
  fetchTenantMembers,
  knowledgeApi,
  workflowsApi,
  type AuthSession,
  type WorkflowRunListFilters,
} from "@/lib/api";

export function workflowQueries(session: AuthSession, workflowId: string) {
  const { tenantId, principalId } = session;
  const key = (kind: string) => [kind, tenantId, workflowId, principalId] as const;
  const api = workflowsApi(session);
  return {
    detail: {
      queryKey: key("workflow"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.get(workflowId, signal),
      retry: false,
    },
    runs: (limitOrFilters: number | WorkflowRunListFilters) => ({
      queryKey: [...key("workflow-runs"), limitOrFilters] as const,
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listRuns(workflowId, limitOrFilters, signal),
    }),
    runDetail: (runId: string) => ({
      queryKey: ["workflow-run-detail", tenantId, runId, principalId] as const,
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.getRun(runId, signal),
    }),
    runApprovals: (runId: string, revision: number | undefined) => ({
      queryKey: ["workflow-run-approvals", tenantId, runId, principalId, revision] as const,
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listRunApprovals(runId, signal),
    }),
    deployments: {
      queryKey: key("workflow-deployments"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listDeployments(workflowId, signal),
    },
    applications: {
      queryKey: key("workflow-applications"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listApplications(workflowId, signal),
    },
    apiKeys: {
      queryKey: key("workflow-api-keys"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listApiKeys(workflowId, signal),
    },
    versionSchema: (versionRef: string) => ({
      queryKey: ["workflow-version-schema", tenantId, workflowId, principalId, versionRef] as const,
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.getVersionSchema(workflowId, versionRef, signal),
    }),
    schedules: {
      queryKey: key("workflow-schedules"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.listSchedules(workflowId, signal),
    },
    tools: {
      queryKey: key("workflow-inspector-tools"),
      queryFn: ({ signal }: { signal?: AbortSignal } = {}) => api.tools(workflowId, signal),
      staleTime: 30_000,
      retry: false,
    },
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
