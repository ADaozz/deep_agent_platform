import type { ConversationItem, GroupItem, WorkflowItem } from "@/lib/api";
import type { NavPreferences } from "./navigation";

type LinkedResource = { project_id?: string | null; linked_project_ids?: string[]; archived?: boolean };

// A directly owned resource can also appear in linked_project_ids. Keep API order
// and at most one entry per project, independent of which projects are expanded.
function byProject<T extends LinkedResource>(items: readonly T[]) {
  const index = new Map<string, T[]>();
  for (const item of items) {
    if (item.archived) continue;
    const ids = item.linked_project_ids?.length
      ? new Set([item.project_id, ...item.linked_project_ids]) : [item.project_id];
    for (const id of ids) {
      if (!id) continue;
      const entries = index.get(id);
      if (entries) entries.push(item);
      else index.set(id, [item]);
    }
  }
  return index;
}

export function sidebarResources(
  conversations: readonly ConversationItem[], groups: readonly GroupItem[], workflows: readonly WorkflowItem[],
  pins: Pick<NavPreferences, "pinnedGroupIds" | "pinnedWorkflowIds" | "pinnedConversationIds">, activeChat: string | null,
) {
  const groupPins = new Set(pins.pinnedGroupIds);
  const workflowPins = new Set(pins.pinnedWorkflowIds);
  const pinnedSet = new Set(pins.pinnedConversationIds);
  const internal = new Set(groups.map((g) => g.conversation_id));
  for (const w of workflows) if (w.source_conversation_id) internal.add(w.source_conversation_id);
  const chats = conversations.filter((c) => !c.title?.startsWith("群组 · ") && !c.title?.startsWith("工作流 · "));
  const recent = chats.filter((c) => c.manager_kind !== "group_agent" && !internal.has(c.conversation_id)
    && (c.has_messages !== false || activeChat === c.conversation_id));
  const byId = new Map(recent.map((c) => [c.conversation_id, c]));
  const pinned = [...pinnedSet].map((id) => byId.get(id)).filter((c): c is ConversationItem => Boolean(c));
  const visibleConvs = [...pinned, ...recent.filter((c) => !pinnedSet.has(c.conversation_id))].slice(0, 15);
  return {
    projects: {
      chats: byProject(chats.filter((c) => c.has_messages !== false)),
      groups: byProject(groups),
      workflows: byProject(workflows),
    },
    pinnedGroups: groups.filter((g) => !g.archived && groupPins.has(g.group_id)),
    pinnedWorkflows: workflows.filter((w) => !w.archived && workflowPins.has(w.workflow_id)),
    visibleConvs,
    pinnedSet,
  };
}
