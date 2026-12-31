import { type AuthSession, apiClient, segment } from "./transport";

export type WorkflowNodeType =
  | "input"
  | "file_parse"
  | "llm"
  | "tool"
  | "http_request"
  | "knowledge"
  | "code"
  | "condition"
  | "merge"
  | "human_review"
  | "subworkflow"
  | "timer"
  | "for_each"
  | "resource_lease"
  | "output";

export type HttpEntryKind = "web_collect" | "api_request";
export type HttpAuthMode = "connector" | "none";
export type HttpParseMode = "auto" | "json" | "html_text" | "raw";

export type WorkflowEdgeKind = "normal" | "loop_back";
export type WorkflowWireFormat = "json" | "xml";
export type WorkflowFileTransferMode = "multipart" | "base64" | "file_id" | "download_url";
export type MaskingScope = "input_to_llm" | "node_output" | "logs_and_trace" | "api_response";
export type MaskingStrategy = "mask_partial" | "redact" | "placeholder_token";
export type MaskingPreset = "phone_cn" | "id_card_cn" | "bank_card" | "email" | "ipv4" | "secret_key";

export interface WorkflowIOContract {
  format: WorkflowWireFormat;
  xml_root?: string;
  carry_files?: boolean;
  file_transfer_mode?: WorkflowFileTransferMode;
  max_files?: number;
  accepted_file_types?: string[];
}

export interface WorkflowResponseFieldSpec {
  type?: "string" | "number" | "boolean" | "array" | "object" | "file";
  description?: string;
  required?: boolean;
  value_template?: string;
  default?: unknown;
}

export interface MaskingCustomPattern {
  name: string;
  pattern: string;
  replacement?: string;
}

export interface NodeMaskingPolicy {
  enabled: boolean;
  apply_to?: MaskingScope[];
  strategy?: MaskingStrategy;
  presets?: MaskingPreset[];
  target_fields?: string[];
  custom_patterns?: MaskingCustomPattern[];
}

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

export type WorkflowExecutionChannel = "internal" | "external_api";

export interface WorkflowExternalRoleSpec {
  code: string;
  name: string;
  description?: string;
}

export interface WorkflowAssigneePolicy {
  type: "submitter_manager" | "submitter_dept_head" | "biz_dept_owner" | "role" | "input_var";
  code?: string;
  level?: number;
  label?: string;
}

export interface WorkflowCommandSpec {
  code: string;
  params?: Record<string, unknown>;
}

export interface WorkflowNodeSpec {
  id: string;
  type: WorkflowNodeType;
  title?: string;
  description?: string;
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
  retry_policy?: { max_attempts?: number; backoff_seconds?: number; retry_on_side_effect?: boolean };
  knowledge_space_ids?: string[];
  connector_id?: string | null;
  tool_name?: string | null;
  tool_args?: Record<string, unknown>;
  credential_slot?: string | null;
  http_entry_kind?: HttpEntryKind;
  http_scenario?: string | null;
  http_auth_mode?: HttpAuthMode;
  http_method?: "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE";
  http_url?: string;
  http_headers?: Record<string, string>;
  http_query_params?: Record<string, unknown>;
  http_body_type?: "none" | "json" | "text" | "form";
  http_body?: unknown;
  http_parse_mode?: HttpParseMode;
  http_expected_domains?: string[];
  has_side_effect?: boolean;
  review_prompt?: string;
  review_fields?: Array<Record<string, unknown>>;
  reviewer_principal_ids?: string[];
  reviewer_roles?: string[];
  assignee_policy?: WorkflowAssigneePolicy | null;
  approval_mode?: "any_one" | "all";
  status_text?: string;
  emit_commands?: WorkflowCommandSpec[];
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
  merge_join_mode?: "all" | "any" | "quorum";
  merge_quorum?: number;
  merge_cancel_remaining?: boolean;
  timer_mode?: "duration" | "until";
  timer_delay_seconds?: number;
  timer_until?: string;
  items_source?: string;
  item_var?: string;
  for_each_mode?: "code" | "tool" | "subworkflow";
  for_each_on_error?: "continue" | "fail_fast";
  for_each_concurrency?: number;
  lease_action?: "claim" | "release" | "query";
  lease_resource_type?: string;
  lease_keys_source?: string;
  lease_desired_state?: string;
  lease_ttl_seconds?: number | null;
  lease_ttl_template?: string;
  lease_merge_policy?: "presence_union" | "highest_priority" | "numeric_sum";
  lease_priority?: number;
  lease_reconcile_mode?: "connector" | "pull_ack" | "hybrid";
  lease_wait_convergence?: boolean;
  lease_reconcile_tool_activate?: string | null;
  lease_reconcile_tool_deactivate?: string | null;
  artifact_type?: string | null;
  artifact_filename?: string | null;
  output_fields?: Record<string, WorkflowResponseFieldSpec>;
  output_contract?: WorkflowIOContract | null;
  output_file_sources?: string[];
  masking_policy?: NodeMaskingPolicy | null;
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
  type?: "string" | "number" | "boolean" | "date_range" | "file" | "json" | "array";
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

export interface WorkflowEnvVarSpec {
  id: string;
  name: string;
  value_type: "string" | "number" | "secret" | "llm";
  value: string | number;
  description?: string;
}

export interface WorkflowDSL {
  schema_version?: string;
  name: string;
  description?: string;
  inputs?: Record<string, WorkflowInputSpec>;
  input_contract?: WorkflowIOContract;
  state_schema?: Record<string, WorkflowStateFieldSpec>;
  env_vars?: WorkflowEnvVarSpec[];
  external_roles?: WorkflowExternalRoleSpec[];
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
  publication_state?: "draft" | "published" | "changed";
  published_version_num?: number | null;
  external_usage?: WorkflowExternalUsage[];
  source_conversation_id: string | null;
  source_branch_id: string | null;
  archived: boolean;
  can_edit?: boolean;
  can_delete?: boolean;
  created_at: string;
  updated_at: string;
  validation?: WorkflowValidationReport;
  changes?: string[];
  versions?: WorkflowVersionItem[];
  schedules?: WorkflowScheduleItem[];
  environment_configs?: Record<string, Record<string, unknown>>;
  // Summary fields returned by GET /workflows (strictly separating definition, schedule, and run states)
  definition_status?: "draft" | "published" | "archived";
  node_count?: number;
  schedule_id?: string | null;
  schedule_status?: "active" | "paused" | "none";
  schedule_timezone?: string | null;
  schedule_last_run_at?: string | null;
  trigger_type?: "manual" | "schedule";
  latest_trigger_type?: "manual" | "test" | "schedule" | "api" | null;
  cron_expr?: string | null;
  next_run_at?: string | null;
  latest_run_id?: string | null;
  latest_run_status?: WorkflowRunStatus | null;
  latest_run_at?: string | null;
  active_run_count?: number;
  waiting_human_count?: number;
}

export interface WorkflowExternalUsage {
  application_id: string | null;
  application_name: string | null;
  environment: string;
  version_id: string | null;
  version_num: number | null;
  version_ref: string | null;
  run_count: number;
  active_count: number;
  waiting_count: number;
  latest_run_id: string;
  latest_status: WorkflowRunStatus;
  latest_at: string;
  active_run_id: string | null;
}

export interface WorkflowListItem extends WorkflowItem {
  publication_state: "draft" | "published" | "changed";
  published_version_num: number | null;
  external_usage: WorkflowExternalUsage[];
}

export interface WorkflowVersionItem {
  version_id: string;
  workflow_id: string;
  version_num: number;
  name?: string;
  dsl: WorkflowDSL;
  dsl_hash: string;
  short_hash?: string;
  version_ref?: string;
  endpoint_path?: string;
  created_by: string;
  created_at: string;
}

export interface WorkflowApiKeyItem {
  api_key_id: string;
  workflow_id: string;
  pinned_version_id: string | null;
  deployment_id?: string | null;
  application_id?: string | null;
  environment?: "test" | "prod" | null;
  key_kind?: "legacy" | "deployment";
  rotated_from_key_id?: string | null;
  allowed_delegated_approvers?: string[] | null;
  name: string;
  key_prefix: string;
  scopes: string[];
  created_by: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
  api_key?: string;
}

export interface WorkflowVersionContractSchema {
  workflow_id: string;
  workflow_name: string;
  version_id: string;
  version_num: number;
  version_name: string;
  dsl_hash: string;
  short_hash: string;
  version_ref: string;
  endpoint_path: string;
  run_status_path: string;
  review_respond_path: string;
  input_contract: WorkflowIOContract;
  inputs: Record<string, WorkflowInputSpec>;
  output_contract: WorkflowIOContract;
  output_fields: Record<string, WorkflowResponseFieldSpec>;
  masking_nodes: Array<{
    node_id: string;
    title: string;
    node_type: string;
    apply_to: MaskingScope[];
    strategy: MaskingStrategy;
    presets: MaskingPreset[];
    target_fields: string[];
  }>;
  sample_request: string;
  sample_response: string;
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
  http_status?: number;
  response_bytes?: number;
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
  trigger_type: "manual" | "test" | "schedule" | "api";
  execution_channel?: WorkflowExecutionChannel;
  environment?: WorkflowEnvironment;
  deployment_id?: string | null;
  application_id?: string | null;
  api_key_id?: string | null;
  business_key?: string | null;
  revision?: number;
  current_steps?: WorkflowCurrentStepItem[];
  next_poll_after?: number | null;
  snapshot_available?: boolean;
  schedule_id: string | null;
  status: WorkflowRunStatus;
  inputs: Record<string, unknown>;
  outputs: Record<string, unknown>;
  dsl_snapshot?: WorkflowDSL | null;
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
  environment?: "test" | "prod";
  deployment_id?: string | null;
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

export type WorkflowEnvironment = "debug" | "test" | "prod" | "legacy";

export interface WorkflowApplicationItem {
  application_id: string;
  tenant_id: string;
  workspace_id: string;
  project_id?: string | null;
  workflow_id: string;
  name: string;
  description: string;
  status: "active" | "disabled";
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDeploymentItem {
  deployment_id: string;
  tenant_id: string;
  workspace_id: string;
  project_id?: string | null;
  workflow_id: string;
  version_id: string;
  version_num?: number | null;
  version_ref?: string | null;
  environment: "test" | "prod";
  status: "active" | "paused" | "retired";
  connector_config_version: number;
  connector_bindings: Record<string, string>;
  execution_policy: Record<string, unknown>;
  applications?: Array<{ application_id: string; name: string; status: string; allowed_scopes: string[] }>;
  stats?: { total_runs: number; active_runs: number; waiting_runs: number; completed_runs: number; failed_runs: number };
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface WorkflowApprovalTaskItem {
  task_id: string;
  tenant_id: string;
  workflow_id: string;
  workflow_run_id: string;
  environment: WorkflowEnvironment;
  deployment_id?: string | null;
  application_id?: string | null;
  node_id: string;
  activation_seq: number;
  revision: number;
  status: "pending" | "approved" | "rejected" | "skipped" | "cancelled" | "expired";
  title?: string;
  prompt?: string;
  review_fields?: Array<Record<string, unknown>>;
  allowed_actions?: string[];
  decision?: string | null;
  decided_by_label?: string | null;
  decided_by_actor_type?: string | null;
  comment?: string | null;
  created_at: string;
  decided_at?: string | null;
}

export interface WorkflowCurrentStepItem {
  node_id: string;
  node_type: string;
  status: string;
  task_id?: string | null;
  activation_seq?: number | null;
  allowed_actions?: string[];
  prompt?: string | null;
}

export interface WorkflowRunListFilters {
  limit?: number;
  channel?: WorkflowExecutionChannel | null;
  environment?: string | null;
  version_id?: string | null;
  application_id?: string | null;
  deployment_id?: string | null;
  business_key?: string | null;
  status?: string | null;
  since?: string | null;
  until?: string | null;
}

export function workflowsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (
      includeArchived = false,
      opts?: { project_id?: string | null; visibility?: "personal" | "project" | "tenant" | null },
      signal?: AbortSignal,
    ) => {
      return http.get<WorkflowListItem[]>("/workflows", {
        include_archived: includeArchived || undefined,
        project_id: opts?.project_id,
        visibility: opts?.visibility,
      }, signal);
    },
    get: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowItem>(`/workflows/${segment(workflowId)}`, undefined, signal),
    create: (body: {
      workspace_id?: string;
      project_id?: string | null;
      visibility?: "personal" | "project" | "tenant";
      dsl: WorkflowDSL;
    }) =>
      http.post<WorkflowItem>("/workflows", { workspace_id: session.workspaceId, ...body }),
    tools: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowTool[]>(`/workflows/${segment(workflowId)}/tools`, undefined, signal),
    validate: (workflowId: string) =>
      http.post<WorkflowValidationReport>(`/workflows/${segment(workflowId)}/validate`, {}),
    updateDraft: (workflowId: string, dsl: WorkflowDSL) => http.put<WorkflowItem>(`/workflows/${segment(workflowId)}/draft`, { dsl }),
    patchDraft: (workflowId: string, operations: Array<Record<string, unknown>>) =>
      http.patch<WorkflowItem>(`/workflows/${segment(workflowId)}/draft`, { operations }),
    updateEnvironmentConfigs: (workflowId: string, environmentConfigs: Record<string, Record<string, unknown>>) =>
      http.put<WorkflowItem>(`/workflows/${segment(workflowId)}/environments`, { environment_configs: environmentConfigs }),
    publish: (workflowId: string, body?: { name?: string }) =>
      http.post<WorkflowVersionItem>(`/workflows/${segment(workflowId)}/publish`, body ?? {}),
    listVersions: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowVersionItem[]>(`/workflows/${segment(workflowId)}/versions`, undefined, signal),
    renameVersion: (workflowId: string, versionId: string, name: string) =>
      http.patch<WorkflowVersionItem>(
        `/workflows/${segment(workflowId)}/versions/${segment(versionId)}`,
        { name },
      ),
    getVersionSchema: (workflowId: string, versionRef: string, signal?: AbortSignal) =>
      http.get<WorkflowVersionContractSchema>(
        `/workflows/${segment(workflowId)}/versions/${segment(versionRef)}/schema`,
        undefined,
        signal,
      ),
    listApplications: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowApplicationItem[]>(`/workflows/${segment(workflowId)}/applications`, undefined, signal),
    createApplication: (workflowId: string, body: { name: string; description?: string }) =>
      http.post<WorkflowApplicationItem>(`/workflows/${segment(workflowId)}/applications`, body),
    listDeployments: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowDeploymentItem[]>(`/workflows/${segment(workflowId)}/deployments`, undefined, signal),
    createDeployment: (
      workflowId: string,
      body: {
        version_id: string;
        environment: "test" | "prod";
        connector_bindings?: Record<string, string>;
        application_ids?: string[];
      },
    ) => http.post<WorkflowDeploymentItem>(`/workflows/${segment(workflowId)}/deployments`, body),
    updateDeployment: (
      workflowId: string,
      deploymentId: string,
      body: { status?: "active" | "paused" | "retired"; connector_bindings?: Record<string, string>; application_ids?: string[] },
    ) => http.patch<WorkflowDeploymentItem>(`/workflows/${segment(workflowId)}/deployments/${segment(deploymentId)}`, body),
    listApiKeys: (workflowId: string, signal?: AbortSignal) =>
      http.get<WorkflowApiKeyItem[]>(`/workflows/${segment(workflowId)}/api-keys`, undefined, signal),
    createApiKey: (
      workflowId: string,
      body: {
        name: string;
        pinned_version_id?: string | null;
        deployment_id?: string | null;
        application_id?: string | null;
        environment?: "test" | "prod" | null;
        scopes?: string[];
        expires_in_days?: number | null;
        allowed_delegated_approvers?: string[] | null;
      },
    ) => http.post<WorkflowApiKeyItem>(`/workflows/${segment(workflowId)}/api-keys`, body),
    rotateApiKey: (workflowId: string, apiKeyId: string, body?: { name?: string; expires_in_days?: number | null }) =>
      http.post<WorkflowApiKeyItem>(`/workflows/${segment(workflowId)}/api-keys/${segment(apiKeyId)}/rotate`, body ?? {}),
    revokeApiKey: (workflowId: string, apiKeyId: string) =>
      http.delete<WorkflowApiKeyItem>(`/workflows/${segment(workflowId)}/api-keys/${segment(apiKeyId)}`),
    delete: (workflowId: string, expectedUpdatedAt: string) =>
      http.delete(`/workflows/${segment(workflowId)}`, { expected_updated_at: expectedUpdatedAt }),
    archive: (workflowId: string, archived = true) =>
      http.post<WorkflowItem>(`/workflows/${segment(workflowId)}/archive?archived=${archived ? "true" : "false"}`, { archived }),
    ensureConversation: (workflowId: string, signal?: AbortSignal) =>
      http.post<{ workflow_id: string; conversation_id: string; branch_id: string }>(
        `/workflows/${segment(workflowId)}/conversation`,
        undefined,
        signal,
      ),
    startRun: (
      workflowId: string,
      body: {
        trigger_type?: "manual" | "test";
        environment?: "debug" | "test" | "prod";
        version_id?: string | null;
        deployment_id?: string | null;
        inputs?: Record<string, unknown>;
        business_key?: string | null;
        execute_inline?: boolean;
        debug_review_mode?: "pause" | "auto_approve" | "auto_reject";
        dsl_override?: WorkflowDSL | null;
      } = {},
    ) => http.post<WorkflowRunItem>(`/workflows/${segment(workflowId)}/runs`, body),
    runNode: (
      workflowId: string,
      nodeId: string,
      body: { inputs?: Record<string, unknown>; dsl?: WorkflowDSL | null; source_run_id?: string | null; mock_review_decision?: "approve" | "reject" | "skip" } = {},
      signal?: AbortSignal,
    ) => http.post<WorkflowNodeRunItem>(`/workflows/${segment(workflowId)}/nodes/${segment(nodeId)}/run`, body, signal),
    listRuns: (workflowId: string, limitOrFilters: number | WorkflowRunListFilters = 20, signal?: AbortSignal) => {
      const params =
        typeof limitOrFilters === "number"
          ? { limit: limitOrFilters }
          : {
              limit: limitOrFilters.limit ?? 20,
              channel: limitOrFilters.channel,
              environment: limitOrFilters.environment,
              version_id: limitOrFilters.version_id,
              application_id: limitOrFilters.application_id,
              deployment_id: limitOrFilters.deployment_id,
              business_key: limitOrFilters.business_key,
              status: limitOrFilters.status,
              since: limitOrFilters.since,
              until: limitOrFilters.until,
            };
      return http.get<WorkflowRunItem[]>(`/workflows/${segment(workflowId)}/runs`, params, signal);
    },
    getRun: (workflowRunId: string, signal?: AbortSignal) =>
      http.get<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}`, undefined, signal),
    listRunApprovals: (workflowRunId: string, signal?: AbortSignal) =>
      http.get<WorkflowApprovalTaskItem[]>(`/workflow-runs/${segment(workflowRunId)}/approvals`, undefined, signal),
    completeTask: (
      taskId: string,
      body: {
        action: "approve" | "reject" | "skip" | "submit";
        expected_revision?: number;
        comment?: string;
        values?: Record<string, unknown>;
        attachment_file_ids?: string[];
        idempotency_key?: string;
      },
    ) => http.post<WorkflowRunItem>(`/workflow-tasks/${segment(taskId)}/complete`, body),
    respondReview: (
      workflowRunId: string,
      nodeId: string,
      body: {
        approved: boolean;
        action?: "submit" | "approve" | "reject" | "skip";
        task_id?: string;
        expected_revision?: number;
        comment?: string;
        reason?: string;
        attachment_file_ids?: string[];
        values?: Record<string, unknown>;
        execute_inline?: boolean;
      },
    ) =>
      http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/nodes/${segment(nodeId)}/respond`, body),
    recoverCredential: (
      workflowRunId: string,
      nodeId: string,
      body: {
        connector_id?: string | null;
        save_to_draft?: boolean;
        execute_inline?: boolean;
      } = {},
    ) =>
      http.post<WorkflowRunItem & { connector_id?: string; test_result?: Record<string, unknown> }>(
        `/workflow-runs/${segment(workflowRunId)}/nodes/${segment(nodeId)}/recover-credential`,
        body,
      ),
    resumeRun: (workflowRunId: string, body: { retry_node_id?: string | null; replay_downstream?: boolean; execute_inline?: boolean } = {}) =>
      http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/resume`, body),
    cancelRun: (workflowRunId: string) => http.post<WorkflowRunItem>(`/workflow-runs/${segment(workflowRunId)}/cancel`),
    listSchedules: (workflowId?: string, signal?: AbortSignal) =>
      http.get<WorkflowScheduleItem[]>("/workflow-schedules", { workflow_id: workflowId }, signal),
    createSchedule: (
      workflowId: string,
      body: {
        name: string;
        schedule_type: "once" | "cron" | "interval";
        cron_expr?: string | null;
        run_at?: string | null;
        timezone?: string;
        environment?: "test" | "prod";
        deployment_id?: string | null;
        inputs?: Record<string, unknown>;
      },
    ) =>
      http.post<WorkflowScheduleItem>(`/workflows/${segment(workflowId)}/schedules`, body),
    previewSchedule: (body: { cron_expr: string; timezone?: string }, signal?: AbortSignal) =>
      http.post<{ valid: boolean; next_run_at: string | null; error?: string }>(
        "/workflow-schedules/preview",
        body,
        signal,
      ),
    updateSchedule: (
      scheduleId: string,
      body: { status?: "active" | "paused" | "cancelled"; cron_expr?: string; timezone?: string; name?: string },
    ) => http.patch<WorkflowScheduleItem>(`/workflow-schedules/${segment(scheduleId)}`, body),
    deleteSchedule: (scheduleId: string) => http.delete<void>(`/workflow-schedules/${segment(scheduleId)}`),
    listTemplates: (signal?: AbortSignal) =>
      http.get<
        Array<{
          template_id: string;
          name: string;
          category: string;
          description: string;
          tags: string[];
          node_count: number;
          dsl: WorkflowDSL;
        }>
      >("/workflow-templates", undefined, signal),
    createFromTemplate: (body: {
      template_id: string;
      workspace_id: string;
      name?: string;
      project_id?: string | null;
      visibility?: "personal" | "project" | "tenant";
    }) => http.post<WorkflowItem>("/workflows/from-template", body),
    listResourceStates: (
      workflowId: string,
      params?: { environment?: string; resource_type?: string },
      signal?: AbortSignal,
    ) =>
      http.get<{ count: number; items: Array<Record<string, unknown>> }>(
        `/workflows/${segment(workflowId)}/resource-states`,
        params,
        signal,
      ),
    listWebhookOutbox: (
      workflowId: string,
      params?: { status?: string; limit?: number },
      signal?: AbortSignal,
    ) =>
      http.get<Array<Record<string, unknown>>>(
        `/workflows/${segment(workflowId)}/webhook-outbox`,
        params,
        signal,
      ),
    replayWebhookOutbox: (workflowId: string, outboxId: string) =>
      http.post<Record<string, unknown>>(
        `/workflows/${segment(workflowId)}/webhook-outbox/${segment(outboxId)}/replay`,
      ),
  };
}
