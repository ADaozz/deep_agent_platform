import { type AuthSession, apiClient, segment } from "./transport";
import { type MessageAttachment } from "./conversations";

export interface GroupItem {
  group_id: string;
  tenant_id: string;
  workspace_id: string;
  scope?: "personal" | "project" | "organization";
  project_id?: string | null;
  project_name?: string | null;
  linked_project_ids?: string[];
  linked_project_names?: string[];
  execution_source_summary?: string | null;
  conversation_id: string;
  default_branch_id: string;
  name: string;
  description: string;
  default_agent_id: string | null;
  knowledge_space_ids: string[];
  connector_ids: string[];
  max_collab_rounds: number;
  max_concurrency: number;
  max_delegation_depth: number;
  token_budget: number;
  archived: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
  // Real backend summary fields returned by GET /groups
  agent_count?: number;
  member_count?: number;
  last_message_preview?: string | null;
  last_message_sender?: string | null;
  last_activity_at?: string;
  running_agent_count?: number;
  waiting_action_count?: number;
}

export interface GroupMemberItem {
  group_id: string;
  principal_id: string;
  role: "owner" | "member";
  display_name: string;
  email: string;
  joined_at: string;
}

export interface GroupAgentItem {
  agent_id: string;
  group_id: string;
  name: string;
  avatar: string;
  role_description: string;
  model_id: string;
  skill_ids: string[];
  connector_ids: string[];
  knowledge_space_ids: string[];
  max_tokens: number;
  is_default: boolean;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface GroupReactionReactor {
  kind: "user" | "agent";
  id: string;
  name: string;
}

export interface GroupReactionSummary {
  emoji: string;
  count: number;
  reacted_by_me: boolean;
  reactors: GroupReactionReactor[];
}

export interface GroupRolePreset {
  role_id: string;
  name: string;
  role_description: string;
}

export interface GroupTeamPreset {
  team_id: string;
  name: string;
  role_ids: string[];
  role_names: string[];
  default_role_id: string;
  default_role_name: string;
  goal: string;
}

export interface GroupPresetsResponse {
  roles: GroupRolePreset[];
  teams: GroupTeamPreset[];
}

export interface GroupMessageItem {
  node_id: string;
  branch_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  run_id: string | null;
  attachments: MessageAttachment[];
  created_at: string;
  sender_kind: "user" | "agent" | "system";
  sender_id: string;
  sender_name: string;
  sender_avatar: string;
  reply_to_node_id: string | null;
  mentions: string[];
  proactive: boolean;
  reactions?: GroupReactionSummary[];
}

export type GroupTaskStatus =
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export interface GroupTaskItem {
  task_id: string;
  group_id: string;
  trigger_message_id: string | null;
  initiator_principal_id: string;
  owner_agent_id: string | null;
  parent_task_id: string | null;
  status: GroupTaskStatus;
  round_count: number;
  delegation_depth: number;
  max_rounds: number;
  max_depth: number;
  run_id: string | null;
  error_message: string | null;
  latest_summary?: string | null;
  has_trace?: boolean;
  created_at: string;
  updated_at: string;
}

export interface GroupTaskTraceStep {
  id: string;
  kind: string;
  status: string;
  summary: string;
  timestamp?: string | null;
  duration_ms?: number | null;
  search_kind?: string;
  source_count?: number;
}

export interface GroupTaskTraceDetail {
  task_id: string;
  group_id: string;
  run_id: string | null;
  status: GroupTaskStatus;
  error_message: string | null;
  latest_summary: string | null;
  has_trace: boolean;
  steps: GroupTaskTraceStep[];
  created_at: string;
  updated_at: string;
}

export interface GroupDetailResponse {
  group: GroupItem;
  members: GroupMemberItem[];
  agents: GroupAgentItem[];
}

export function groupsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (
      includeArchived = false,
      opts?: { project_id?: string | null; scope?: "personal" | "project" | "organization" | null },
    ) => {
      return http.get<GroupItem[]>("/groups", {
        include_archived: includeArchived || undefined,
        project_id: opts?.project_id,
        scope: opts?.scope,
      });
    },
    presets: () => http.get<GroupPresetsResponse>("/groups/presets"),
    applyTeamPreset: (groupId: string, teamId: string) =>
      http.post<GroupAgentItem[]>(`/groups/${segment(groupId)}/presets/${segment(teamId)}`),
    create: (body: {
      name: string;
      description?: string;
      scope?: "personal" | "project" | "organization";
      project_id?: string | null;
      member_principal_ids?: string[];
      knowledge_space_ids?: string[];
    }) => http.post<GroupItem>("/groups", body),
    detail: (groupId: string, signal?: AbortSignal) => http.get<GroupDetailResponse>(`/groups/${segment(groupId)}`, undefined, signal),
    update: (
      groupId: string,
      body: Partial<{
        name: string;
        description: string;
        default_agent_id: string;
        knowledge_space_ids: string[];
        connector_ids: string[];
        max_collab_rounds: number;
        max_delegation_depth: number;
        archived: boolean;
      }>,
    ) => http.patch<GroupItem>(`/groups/${segment(groupId)}`, body),
    inviteMember: (groupId: string, principalId: string, role: "owner" | "member" = "member") =>
      http.post<GroupMemberItem>(`/groups/${segment(groupId)}/members`, { principal_id: principalId, role }),
    removeMember: (groupId: string, principalId: string) => http.delete<void>(`/groups/${segment(groupId)}/members/${segment(principalId)}`),
    addAgent: (
      groupId: string,
      body: {
        name: string;
        role_description?: string;
        model_id?: string;
        is_default?: boolean;
        knowledge_space_ids?: string[];
      },
    ) => http.post<GroupAgentItem>(`/groups/${segment(groupId)}/agents`, body),
    updateAgent: (groupId: string, agentId: string, body: Partial<GroupAgentItem>) =>
      http.patch<GroupAgentItem>(`/groups/${segment(groupId)}/agents/${segment(agentId)}`, body),
    removeAgent: (groupId: string, agentId: string) => http.delete<void>(`/groups/${segment(groupId)}/agents/${segment(agentId)}`),
    messages: (groupId: string, signal?: AbortSignal) => http.get<GroupMessageItem[]>(`/groups/${segment(groupId)}/messages`, undefined, signal),
    tasks: (groupId: string, limit = 30, offset = 0) =>
      http.get<GroupTaskItem[]>(`/groups/${segment(groupId)}/tasks`, { limit, offset }),
    tasksPage: async (
      groupId: string,
      limit = 30,
      offset = 0,
      signal?: AbortSignal,
    ): Promise<{ items: GroupTaskItem[]; hasMore: boolean }> => {
      const resp = await http.raw(`/groups/${segment(groupId)}/tasks`, { limit, offset }, signal);
      const items = (await resp.json()) as GroupTaskItem[];
      const hasMore = resp.headers.get("X-Has-More") === "true";
      return { items: Array.isArray(items) ? items : [], hasMore };
    },
    taskTrace: (groupId: string, taskId: string) =>
      http.get<GroupTaskTraceDetail>(`/groups/${segment(groupId)}/tasks/${segment(taskId)}/trace`),
    stopTasks: (groupId: string) => http.post<GroupTaskItem[]>(`/groups/${segment(groupId)}/tasks/stop`),
    reactMessage: (
      groupId: string,
      nodeId: string,
      emoji: string,
      action: "add" | "remove" | "toggle" = "toggle",
    ) =>
      http.post<{
        node_id: string;
        emoji: string;
        action: "add" | "remove";
        reactions: GroupReactionSummary[];
      }>(`/groups/${segment(groupId)}/messages/${segment(nodeId)}/reactions`, { emoji, action }),
    postMessage: (
      groupId: string,
      body: { content: string; reply_to_node_id?: string | null; attachment_ids?: string[]; trigger_agents?: boolean },
    ) =>
      http.post<{
        message: GroupMessageItem;
        routing_mode: string;
        triggered_agent_ids: string[];
        tasks?: Array<{
          task_id: string;
          owner_agent_id: string | null;
          status: string;
          error_message?: string | null;
        }>;
        replies: GroupMessageItem[];
      }>(`/groups/${segment(groupId)}/messages`, body),
  };
}
