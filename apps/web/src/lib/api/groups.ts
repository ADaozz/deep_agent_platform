import { parseGroupBlocks, verifiedBlock, type GroupMessageBlock, type ResourceBlock } from "./groupBlocks";
import { type AuthSession, apiClient, segment } from "./transport";
import type { ManagedSessionStatus, MessageAttachment } from "./conversations";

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
  role: "owner" | "admin" | "member";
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
  source?: "public" | "custom";
  model_id?: string;
}

export interface CustomTeamMemberSpec {
  source: "public" | "custom";
  role_id: string;
  name: string;
  role_description?: string;
  model_id?: string;
}

export interface GroupTeamPreset {
  team_id: string;
  name: string;
  source?: "public" | "custom";
  role_ids: string[];
  role_names: string[];
  member_roles?: CustomTeamMemberSpec[];
  default_role_id: string;
  default_role_name: string;
  goal: string;
}

export interface GroupPresetsResponse {
  roles: GroupRolePreset[];
  teams: GroupTeamPreset[];
  custom_roles?: GroupRolePreset[];
  custom_teams?: GroupTeamPreset[];
}

export interface GroupInviteItem {
  invite_id: string;
  group_id: string;
  token: string;
  created_by: string;
  expires_at: string;
  max_uses: number | null;
  use_count: number;
  revoked_at: string | null;
  created_at: string;
}

export interface GroupInvitePreview {
  invite_id: string;
  token: string;
  group_id: string;
  group_name: string;
  group_description: string;
  scope: string;
  tenant_id: string;
  tenant_name: string;
  inviter_name: string;
  member_count: number;
  agent_count: number;
  expires_at: string;
  already_member: boolean;
  can_join: boolean;
  reason: string | null;
}

export interface GroupInviteAcceptResult {
  group_id: string;
  tenant_id: string;
  workspace_id: string;
  group_name: string;
  already_member: boolean;
  joined: boolean;
}

export interface GroupMessageItem {
  schema_version: 1;
  blocks: GroupMessageBlock[];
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
  | "QUEUED"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

interface SessionCommand {
  expected_version: number;
  expected_run_id: string | null;
  idempotency_key: string;
}

export interface ManagedSessionItem {
  conversation_id: string;
  branch_id: string;
  project_id?: string | null;
  title: string;
  manager_kind: "group_agent";
  manager_group_id: string;
  group_name: string;
  manager_agent_id: string | null;
  agent_name: string;
  agent_avatar: string;
  control_owner: "user" | "agent";
  control_principal_id: string | null;
  control_version: number;
  trigger_source: string;
  session_status: ManagedSessionStatus;
  last_summary: string;
  execution_policy: Record<string, unknown>;
  model_id: string;
  latest_run_id: string | null;
  latest_run_status: string | null;
  has_messages: boolean;
  created_at: string;
  updated_at: string;
}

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
    listCustomRoles: () => http.get<GroupRolePreset[]>("/groups/custom-roles"),
    createCustomRole: (body: { name: string; role_description?: string; model_id?: string }) =>
      http.post<GroupRolePreset>("/groups/custom-roles", body),
    updateCustomRole: (roleId: string, body: Partial<{ name: string; role_description: string; model_id: string }>) =>
      http.patch<GroupRolePreset>(`/groups/custom-roles/${segment(roleId)}`, body),
    deleteCustomRole: (roleId: string) =>
      http.delete<{ role_id: string; deleted: boolean }>(`/groups/custom-roles/${segment(roleId)}`),
    listCustomTeams: () => http.get<GroupTeamPreset[]>("/groups/custom-teams"),
    createCustomTeam: (body: {
      name: string;
      goal?: string;
      member_roles: CustomTeamMemberSpec[];
      default_role_id?: string;
    }) => http.post<GroupTeamPreset>("/groups/custom-teams", body),
    updateCustomTeam: (
      teamId: string,
      body: Partial<{
        name: string;
        goal: string;
        member_roles: CustomTeamMemberSpec[];
        default_role_id: string;
      }>,
    ) => http.patch<GroupTeamPreset>(`/groups/custom-teams/${segment(teamId)}`, body),
    deleteCustomTeam: (teamId: string) =>
      http.delete<{ team_id: string; deleted: boolean }>(`/groups/custom-teams/${segment(teamId)}`),
    applyTeamPreset: (groupId: string, teamId: string) =>
      http.post<GroupAgentItem[]>(`/groups/${segment(groupId)}/presets/${segment(teamId)}`),
    dissolve: (groupId: string) =>
      http.delete<{ group_id: string; dissolved: boolean }>(`/groups/${segment(groupId)}`),
    createInvite: (
      groupId: string,
      body?: { expires_hours?: number; max_uses?: number | null; regenerate?: boolean },
    ) => http.post<GroupInviteItem>(`/groups/${segment(groupId)}/invites`, body ?? {}),
    listInvites: (groupId: string) =>
      http.get<GroupInviteItem[]>(`/groups/${segment(groupId)}/invites`),
    revokeInvite: (groupId: string, inviteId: string) =>
      http.delete<{ invite_id: string; revoked: boolean }>(
        `/groups/${segment(groupId)}/invites/${segment(inviteId)}`,
      ),
    previewInvite: (token: string) =>
      http.get<GroupInvitePreview>(`/groups/invites/${segment(token)}`),
    acceptInvite: (token: string) =>
      http.post<GroupInviteAcceptResult>(`/groups/invites/${segment(token)}/accept`),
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
    messages: async (groupId: string, signal?: AbortSignal) => {
      const messages = await http.get<GroupMessageItem[]>(`/groups/${segment(groupId)}/messages`, undefined, signal);
      return messages
        .filter(message => message?.schema_version === 1 && Array.isArray(message.blocks))
        .map(message => ({
          ...message,
          blocks: message.sender_kind === "agent" ? parseGroupBlocks(message.blocks) : [],
        }));
    },
    resolveBlock: async (groupId: string, nodeId: string, block: ResourceBlock, signal: AbortSignal, groupWorkspaceId?: string) => {
      const raw = await http.get<unknown>(
        `/groups/${segment(groupId)}/messages/${segment(nodeId)}/blocks/${segment(block.block_id)}`, undefined, signal,
      );
      const fresh = verifiedBlock(raw, block, session.workspaceId, groupWorkspaceId);
      if (fresh.resource.group_id && fresh.resource.group_id !== groupId) throw new Error("资源不可用");
      return fresh;
    },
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
    sessions: (groupId: string, agentId?: string, signal?: AbortSignal) =>
      http.get<ManagedSessionItem[]>(
        `/groups/${segment(groupId)}/sessions`,
        agentId ? { agent_id: agentId } : undefined,
        signal,
      ),
    createManagedSession: (
      groupId: string,
      agentId: string,
      body: {
        title: string;
        initial_instruction?: string;
        model_id?: string;
        max_runs?: number;
        idempotency_key: string;
      },
    ) => http.post<ManagedSessionItem>(`/groups/${segment(groupId)}/agents/${segment(agentId)}/sessions`, body),
    instructManagedSession: (
      groupId: string,
      conversationId: string,
      body: SessionCommand & { instruction: string; mode?: "auto" | "steer" | "follow_up" },
    ) => http.post<Record<string, unknown>>(`/groups/${segment(groupId)}/sessions/${segment(conversationId)}/instruct`, body),
    controlManagedSession: (
      groupId: string,
      conversationId: string,
      body: SessionCommand & { action: "pause" | "resume" | "cancel"; expected_task_id?: string },
    ) => http.post<{ run_id: string | null; status: string }>(`/groups/${segment(groupId)}/sessions/${segment(conversationId)}/control`, body),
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
      body: { idempotency_key: string; content: string; reply_to_node_id?: string | null; attachment_ids?: string[]; trigger_agents?: boolean },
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
      }>(`/groups/${segment(groupId)}/messages`, body),
  };
}
