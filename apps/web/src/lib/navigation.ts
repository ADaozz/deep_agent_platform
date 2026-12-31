"use client";

export type WorkflowWorkspaceTab = "design" | "runs";
export type WorkflowLegacyOverlay = "debug" | "api" | "settings";

export type WorkspaceRoute =
  | { kind: "chat-new" }
  | { kind: "chat"; conversationId: string; branchId: string | null }
  | { kind: "library"; conversationId?: string | null }
  | { kind: "projects" }
  | { kind: "groups" }
  | { kind: "group"; groupId: string }
  | { kind: "group-join"; token: string }
  | { kind: "workflows" }
  | {
      kind: "workflow";
      workflowId: string;
      tab?: WorkflowWorkspaceTab;
      overlay?: WorkflowLegacyOverlay | null;
      runId: string | null;
      nodeId?: string | null;
      versionId?: string | null;
    };

const VALID_WORKFLOW_TABS = new Set<WorkflowWorkspaceTab>(["design", "runs"]);
const LEGACY_WORKFLOW_OVERLAYS = new Set<WorkflowLegacyOverlay>(["debug", "api", "settings"]);

export function resolveWorkflowWorkspaceTab(
  route: Extract<WorkspaceRoute, { kind: "workflow" }>,
): WorkflowWorkspaceTab {
  if (route.tab && VALID_WORKFLOW_TABS.has(route.tab)) return route.tab;
  return route.runId ? "runs" : "design";
}

export function resolveWorkflowInitialOverlay(
  route: Extract<WorkspaceRoute, { kind: "workflow" }>,
): WorkflowLegacyOverlay | null {
  return route.overlay && LEGACY_WORKFLOW_OVERLAYS.has(route.overlay) ? route.overlay : null;
}

export type PrimaryNavSection = "chat" | "library" | "projects" | "groups" | "workflows";

export function parseWorkspaceRoute(pathname: string, search: string): WorkspaceRoute {
  const cleanPath = (pathname || "/").replace(/\/+$/, "") || "/";
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);

  if (cleanPath === "/" || cleanPath === "/chat") {
    const legacyView = params.get("view");
    const legacyConv = params.get("conv");
    const legacyBranch = params.get("branch");
    if (legacyView === "library") return { kind: "library" };
    if (legacyConv) return { kind: "chat", conversationId: legacyConv, branchId: legacyBranch };
    return { kind: "chat-new" };
  }

  if (cleanPath === "/chat/new") {
    return { kind: "chat-new" };
  }

  if (cleanPath.startsWith("/chat/")) {
    const convId = decodeURIComponent(cleanPath.slice("/chat/".length));
    if (convId && convId !== "new") {
      return { kind: "chat", conversationId: convId, branchId: params.get("branch") };
    }
    return { kind: "chat-new" };
  }

  if (cleanPath === "/library") {
    const conversationId = params.get("conversation");
    return conversationId ? { kind: "library", conversationId } : { kind: "library" };
  }

  if (cleanPath === "/projects") {
    return { kind: "projects" };
  }

  if (cleanPath === "/groups") {
    return { kind: "groups" };
  }

  if (cleanPath.startsWith("/groups/join/")) {
    const token = decodeURIComponent(cleanPath.slice("/groups/join/".length));
    if (token) return { kind: "group-join", token };
    return { kind: "groups" };
  }

  if (cleanPath.startsWith("/groups/")) {
    const groupId = decodeURIComponent(cleanPath.slice("/groups/".length));
    if (groupId) return { kind: "group", groupId };
    return { kind: "groups" };
  }

  if (cleanPath === "/workflows") {
    return { kind: "workflows" };
  }

  if (cleanPath.startsWith("/workflows/")) {
    const workflowId = decodeURIComponent(cleanPath.slice("/workflows/".length));
    if (workflowId) {
      const rawTab = params.get("tab");
      const tab: WorkflowWorkspaceTab | undefined =
        rawTab && VALID_WORKFLOW_TABS.has(rawTab as WorkflowWorkspaceTab)
          ? (rawTab as WorkflowWorkspaceTab)
          : undefined;
      const overlay: WorkflowLegacyOverlay | undefined =
        rawTab && LEGACY_WORKFLOW_OVERLAYS.has(rawTab as WorkflowLegacyOverlay)
          ? (rawTab as WorkflowLegacyOverlay)
          : undefined;
      const runId = params.get("run") ?? params.get("run_id");
      const nodeId = params.get("node");
      const versionId = params.get("version");
      return {
        kind: "workflow",
        workflowId,
        ...(tab ? { tab } : {}),
        ...(overlay ? { overlay } : {}),
        runId,
        ...(nodeId ? { nodeId } : {}),
        ...(versionId ? { versionId } : {}),
      };
    }
    return { kind: "workflows" };
  }

  return { kind: "chat-new" };
}

export function workspaceRouteToUrl(route: WorkspaceRoute): string {
  switch (route.kind) {
    case "chat-new":
      return "/chat/new";
    case "chat": {
      const qs = route.branchId ? `?branch=${encodeURIComponent(route.branchId)}` : "";
      return `/chat/${encodeURIComponent(route.conversationId)}${qs}`;
    }
    case "library":
      return route.conversationId
        ? `/library?conversation=${encodeURIComponent(route.conversationId)}`
        : "/library";
    case "projects":
      return "/projects";
    case "groups":
      return "/groups";
    case "group":
      return `/groups/${encodeURIComponent(route.groupId)}`;
    case "group-join":
      return `/groups/join/${encodeURIComponent(route.token)}`;
    case "workflows":
      return "/workflows";
    case "workflow": {
      const sp = new URLSearchParams();
      if (route.tab && route.tab !== "design") sp.set("tab", route.tab);
      if (route.runId) sp.set("run", route.runId);
      if (route.nodeId) sp.set("node", route.nodeId);
      if (route.versionId) sp.set("version", route.versionId);
      const qs = sp.toString();
      return qs ? `/workflows/${encodeURIComponent(route.workflowId)}?${qs}` : `/workflows/${encodeURIComponent(route.workflowId)}`;
    }
  }
}

export function getPrimaryNavSection(route: WorkspaceRoute): PrimaryNavSection {
  switch (route.kind) {
    case "library":
      return "library";
    case "projects":
      return "projects";
    case "groups":
    case "group":
    case "group-join":
      return "groups";
    case "workflows":
    case "workflow":
      return "workflows";
    case "chat-new":
    case "chat":
    default:
      return "chat";
  }
}

export interface NavPreferences {
  pinnedGroupIds: string[];
  pinnedWorkflowIds: string[];
  pinnedConversationIds: string[];
  recentGroupVisits: Record<string, number>;
  recentWorkflowVisits: Record<string, number>;
}

const EMPTY_PREFS: NavPreferences = {
  pinnedGroupIds: [],
  pinnedWorkflowIds: [],
  pinnedConversationIds: [],
  recentGroupVisits: {},
  recentWorkflowVisits: {},
};

function prefsKey(tenantId: string, principalId: string): string {
  return `dap.navPrefs.${tenantId}.${principalId}`;
}

export function loadNavPreferences(tenantId: string, principalId: string): NavPreferences {
  if (typeof window === "undefined") return { ...EMPTY_PREFS };
  try {
    const raw = window.localStorage.getItem(prefsKey(tenantId, principalId));
    if (!raw) return { ...EMPTY_PREFS };
    const parsed = JSON.parse(raw) as Partial<NavPreferences>;
    return {
      pinnedGroupIds: Array.isArray(parsed.pinnedGroupIds) ? parsed.pinnedGroupIds : [],
      pinnedWorkflowIds: Array.isArray(parsed.pinnedWorkflowIds) ? parsed.pinnedWorkflowIds : [],
      pinnedConversationIds: Array.isArray(parsed.pinnedConversationIds) ? parsed.pinnedConversationIds : [],
      recentGroupVisits: parsed.recentGroupVisits && typeof parsed.recentGroupVisits === "object" ? parsed.recentGroupVisits : {},
      recentWorkflowVisits: parsed.recentWorkflowVisits && typeof parsed.recentWorkflowVisits === "object" ? parsed.recentWorkflowVisits : {},
    };
  } catch {
    return { ...EMPTY_PREFS };
  }
}

export function saveNavPreferences(tenantId: string, principalId: string, prefs: NavPreferences): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(prefsKey(tenantId, principalId), JSON.stringify(prefs));
  } catch {
    // Ignore storage quota errors.
  }
}

export interface ListViewMemory {
  query: string;
  filter: string;
  scrollTop: number;
  sort?: string;
  secondaryFilter?: string;
  page?: number;
  pageSize?: number;
  facets?: Record<string, string>;
}

const listViewMemories = new Map<string, ListViewMemory>();

export function getListViewMemory(scopeKey: string, defaultFilter: string): ListViewMemory {
  return (
    listViewMemories.get(scopeKey) ?? {
      query: "",
      filter: defaultFilter,
      scrollTop: 0,
    }
  );
}

export function setListViewMemory(scopeKey: string, next: ListViewMemory): void {
  listViewMemories.set(scopeKey, next);
}

export function formatRelativeActivity(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffMs = Date.now() - d.getTime();
  if (diffMs < 60_000) return "刚刚";
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} 天前`;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
