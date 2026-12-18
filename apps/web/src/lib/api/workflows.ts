import { type AuthSession, apiClient, segment } from "./transport";

export type WorkflowNodeType =
  | "input"
  | "file_parse"
  | "llm"
  | "tool"
  | "knowledge"
  | "code"
  | "condition"
  | "parallel"
  | "merge"
  | "human_review"
  | "subworkflow"
  | "output";

export type WorkflowEdgeKind = "normal" | "loop_back";

export interface WorkflowHumanNotifyChannel {
  id?: string;
  channel_type: "connector" | "webhook";
  label?: string;
  connector_id?: string | null;
  tool_name?: string | null;
  tool_args?: Record<string, unknown>;
  webhook_url?: string | null;
  recipients?: string[];
  title_template?: string;
  message_template?: string;
}

export interface WorkflowOutputFieldSpec {
  type?: "string" | "number" | "boolean" | "array" | "object";
  description?: string;
  required?: boolean;
  enum?: string[];
}

export interface WorkflowStateFieldSpec {
  type?: "string" | "number" | "boolean" | "json" | "list";
  default?: unknown;
  reducer?: "replace" | "append" | "merge";
  description?: string;
}

export interface WorkflowConditionCase {
  id: string;
  label?: string;
  expression: string;
}

export type WorkflowRunStatus =
  | "PENDING"
  | "READY"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "COMPLETED"
  | "FAILED"
  | "SKIPPED"
  | "CANCELLING"
  | "CANCELLED";

export interface WorkflowNodeSpec {
  id: string;
  type: WorkflowNodeType;
  title?: string;
  system_prompt?: string;
  instruction?: string;
  query?: string;
  file_source?: string;
  file_ids?: string[];
  parse_mode?: "auto" | "text" | "table" | "template";
  expression?: string;
  cases?: WorkflowConditionCase[];
  code?: string;
  code_language?: "python";
  model_id?: string | null;
  reasoning_effort?: "default" | "quick" | "think" | "deep";
  temperature?: number | null;
  response_format?: "text" | "json_schema";
  output_schema?: Record<string, WorkflowOutputFieldSpec>;
  skill_refs?: Record<string,string>[];
  failure_policy?: { on_error: "fail" | "skip" | "fallback"; fallback_value?: unknown };
  knowledge_space_ids?: string[];
  connector_id?: string | null;
  tool_name?: string | null;
  tool_args?: Record<string, unknown>;
  credential_slot?: string | null;
  has_side_effect?: boolean;
  review_prompt?: string;
  review_fields?: Array<Record<string, unknown>>;
  reviewer_principal_ids?: string[];
  reviewer_roles?: string[];
  allow_agent_review?: boolean;
  allow_skip?: boolean;
  notify_platform?: boolean;
  notify_channels?: WorkflowHumanNotifyChannel[];
  review_attachment_sources?: string[];
  allow_response_attachments?: boolean;
  require_reason_on_reject?: boolean;
  on_reject?: "cancel" | "continue";
  subworkflow_id?: string | null;
  subworkflow_version_id?: string | null;
  subworkflow_name?: string;
  artifact_type?: string | null;
  artifact_filename?: string | null;
  input_mapping?: Record<string, string>;
  state_updates?: Record<string, string>;
  position?: { x: number; y: number } | null;
}

export interface WorkflowTool {
  connector_id: string;
  connector_name: string;
  connector_slug?: string;
  scope?: "personal" | "organization" | string;
  name: string;
  remote_name: string;
  description: string;
  mutating?: boolean;
  input_schema?: Record<string, unknown>;
}

export interface WorkflowInputSpec {
  type?: "string" | "number" | "boolean" | "date_range" | "file" | "json";
  description?: string;
  required?: boolean;
  default?: unknown;
}

export interface WorkflowEdgeSpec {
  id?: string | null;
  source: string;
  target: string;
  condition_label?: string | null;
  edge_kind?: WorkflowEdgeKind;
  max_iterations?: number;
  stagnation_key?: string | null;
  loop_condition?: string | null;
}

export interface WorkflowDSL {
  schema_version?: string;
  name: string;
  description?: string;
  inputs?: Record<string, WorkflowInputSpec>;
  state_schema?: Record<string, WorkflowStateFieldSpec>;
  nodes: WorkflowNodeSpec[];
  edges: WorkflowEdgeSpec[];
  budget?: {
    max_steps?: number;
    max_tokens?: number;
    max_duration_seconds?: number;
    max_parallel_nodes?: number;
  };
}

export interface WorkflowValidationIssue {
  severity: "error" | "warning";
  code: string;
  message: string;
  node_id?: string | null;
}

export interface WorkflowValidationReport {
  valid: boolean;
  issues: WorkflowValidationIssue[];
}

export interface WorkflowItem {
  workflow_id: string;
  tenant_id: string;
  workspace_id: string;
  project_id: string | null;
  project_name?: string | null;
  linked_project_ids?: string[];
  linked_project_names?: string[];
  owner_principal_id: string;
  visibility: "personal" | "project" | "tenant";
  name: string;
  description: string;
  draft_dsl: WorkflowDSL;
  latest_version_num: number;
  published_version_id: string | null;
  source_conversation_id: string | null;
  source_branch_id: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  validation?: WorkflowValidationReport;
  changes?: string[];
  versions?: WorkflowVersionItem[];
  schedules?: WorkflowScheduleItem[];
  // Summary fields returned by GET /workflows (strictly separating definition, schedule, and run states)
  definition_status?: "draft" | "published" | "archived";
  node_count?: number;
  schedule_id?: string | null;
  schedule_status?: "active" | "paused" | "none";
  schedule_timezone?: string | null;
  schedule_last_run_at?: string | null;
  trigger_type?: "manual" | "schedule";
  latest_trigger_type?: "manual" | "test" | "schedule" | null;
  cron_expr?: string | null;
  next_run_at?: string | null;
  latest_run_id?: string | null;
  latest_run_status?: WorkflowRunStatus | null;
  latest_run_at?: string | null;
  active_run_count?: number;
  waiting_human_count?: number;
}

export interface WorkflowVersionItem {
  version_id: string;
  workflow_id: string;
  version_num: number;
  name?: string;
  dsl: WorkflowDSL;
  dsl_hash: string;
  created_by: string;
  created_at: string;
}

export interface WorkflowNodeTokenUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  cached_tokens?: number;
}

export interface WorkflowNodeRunMetrics {
  duration_ms?: number;
  exec_duration_ms?: number;
  wait_duration_ms?: number;
  waiting_since?: string;
  result_count?: number;
  file_count?: number;
  row_count?: number;
  page_count?: number;
  sheet_count?: number;
  model?: string;
  usage?: WorkflowNodeTokenUsage;
  rounds?: Array<{ attempt: number; metrics?: Omit<WorkflowNodeRunMetrics, "rounds"> }>;
}

export interface WorkflowNodeLogEntry {
  ts: string;
  level: "info" | "success" | "warn" | "error";
  message: string;
  detail?: string;
}

export interface WorkflowNodeRunItem {
  node_run_id: string;
  workflow_run_id: string;
  node_id: string;
  node_type: WorkflowNodeType;
  attempt: number;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  output_text: string;
  output_data: Record<string, unknown>;
  artifact_ids: string[];
  agent_run_id: string | null;
  runtime_thread_id: string | null;
  pending_interaction: Record<string, unknown> | null;
  error_message: string | null;
  side_effect_committed: boolean;
  started_at: string | null;
  completed_at: string | null;
  metrics?: WorkflowNodeRunMetrics | null;
  logs?: WorkflowNodeLogEntry[];
}

export interface WorkflowRunItem {
  workflow_run_id: string;
  workflow_id: string;
  version_id: string | null;
  workspace_id: string;
  principal_id: string;
  trigger_type: "manual" | "test" | "schedule";
  schedule_id: string | null;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  outputs: Record<string, unknown>;
  dsl_snapshot?: WorkflowDSL;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  nodes?: WorkflowNodeRunItem[];
}

export interface WorkflowScheduleItem {
  schedule_id: string;
  workflow_id: string;
  version_id: string;
  name: string;
  schedule_type: "once" | "cron" | "interval";
  cron_expr: string | null;
  timezone: string;
  inputs: Record<string, unknown>;
  status: "active" | "paused" | "revoked" | "cancelled";
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export function workflowsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (
      includeArchived = false,
      opts?: { project_id?: string | null; visibility?: "personal" | "project" | "tenant" | null },
    ) => {
      return http.get<WorkflowItem[]>("/workflows", {
        include_archived: includeArchived || undefined,
        project_id: opts?.project_id,
        visibility: opts?.visibility,
      });
    },
    get: (workflowId: string) => http.get<WorkflowItem>(`/workflows/${segment(workflowId)}`),
    create: (body: {
      workspace_id?: string;
      project_id?: string | null;
      visibility?: "personal" | "project" | "tenant";
      dsl: WorkflowDSL;
    }) =>
      http.post<WorkflowItem>("/workflows", { workspace_id: session.workspaceId, ...body }),
    tools: (workflowId: string) => http.get<WorkflowTool[]>(`/workflows/${segment(workflowId)}/tools`),
    validate: (workflowId: string) =>
      http.post<WorkflowValidationReport>(`/workflows/${segment(workflowId)}/validate`, {}),
    updateDraft: (workflowId: string, dsl: WorkflowDSL) => http.put<WorkflowItem>(`/workflows/${segment(workflowId)}/draft`, { dsl }),
    patchDraft: (workflowId: string, operations: Array<Record<string, unknown>>) =>
      http.patch<WorkflowItem>(`/workflows/${segment(workflowId)}/draft`, { operations }),
    publish: (workflowId: string, body?: { name?: string }) =>
      http.post<WorkflowVersionItem>(`/workflows/${segment(workflowId)}/publish`, body ?? {}),
    listVersions: (workflowId: string) => http.get<WorkflowVersionItem[]>(`/workflows/${segment(workflowId)}/versions`),
    renameVersion: (workflowId: string, versionId: string, name: string) =>
      http.patch<WorkflowVersionItem>(
        `/workflows/${segment(workflowId)}/versions/${segment(versionId)}`,
        { name },
      ),
    archive: (workflowId: string, archived = true) =>
      http.post<WorkflowItem>(`/workflows/${segment(workflowId)}/archive?archived=${archived ? "true" : "false"}`, { archived }),
    ensureConversation: (workflowId: string) =>
      http.post<{ workflow_id: string; conversation_id: string; branch_id: string }>(`/workflows/${segment(workflowId)}/conversation`),
    startRun: (
      workflowId: string,
      body: { trigger_type?: "manual" | "test"; version_id?: string | null; inputs?: Record<string, unknown>; execute_inline?: boolean } = {},
    ) => http.post<WorkflowRunItem>(`/workflows/${segment(workflowId)}/runs`, body),
    listRuns: (workflowId: string, limit = 20) =>
      http.get<WorkflowRunItem[]>(`/workflows/${segment(workflowId)}/runs`, { limit }),
    getRun: (workflowRunId: string) => http.get<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}`),
    respondReview: (
      workflowRunId: string,
      nodeId: string,
      body: {
        approved: boolean;
        action?: "submit" | "approve" | "reject" | "skip";
        comment?: string;
        reason?: string;
        attachment_file_ids?: string[];
        values?: Record<string, unknown>;
        execute_inline?: boolean;
      },
    ) =>
      http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/nodes/${segment(nodeId)}/respond`, body),
    resumeRun: (workflowRunId: string, body: { retry_node_id?: string | null; replay_downstream?: boolean; execute_inline?: boolean } = {}) =>
      http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/resume`, body),
    cancelRun: (workflowRunId: string) => http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/cancel`),
    listSchedules: (workflowId?: string) =>
      http.get<WorkflowScheduleItem[]>("/workflow-schedules", { workflow_id: workflowId }),
    createSchedule: (
      workflowId: string,
      body: {
        name: string;
        schedule_type: "once" | "cron" | "interval";
        cron_expr?: string | null;
        run_at?: string | null;
        timezone?: string;
        inputs?: Record<string, unknown>;
      },
    ) =>
      http.post<WorkflowScheduleItem>(`/workflows/${segment(workflowId)}/schedules`, body),
    previewSchedule: (body: { cron_expr: string; timezone?: string }) =>
      http.post<{ valid: boolean; next_run_at: string | null; error?: string }>(
        "/workflow-schedules/preview",
        body,
      ),
    updateSchedule: (
      scheduleId: string,
      body: { status?: "active" | "paused" | "cancelled"; cron_expr?: string; timezone?: string; name?: string },
    ) => http.patch<WorkflowScheduleItem>(`/workflow-schedules/${segment(scheduleId)}`, body),
    deleteSchedule: (scheduleId: string) => http.delete<void>(`/workflow-schedules/${segment(scheduleId)}`),
  };
}
