"use client";

import type { AttentionItem, AttentionSeverity } from "@/lib/api";

export interface AttentionTreeGroupNode {
  id: string;
  label: string;
  breadcrumbLabels: string[];
  level: "org" | "project" | "group" | "agent" | "workflow";
  count: number;
  maxSeverity: AttentionSeverity;
  oldestCreatedAt: number;
  children: AttentionTreeGroupNode[];
  items: AttentionItem[];
}

interface PathSegment {
  key: string;
  label: string;
  level: AttentionTreeGroupNode["level"];
}

const SEVERITY_RANK: Record<AttentionSeverity, number> = {
  critical: 0,
  high: 1,
  normal: 2,
};

export function resolveItemSeverity(item: AttentionItem): AttentionSeverity {
  if (item.severity === "critical" || item.severity === "high" || item.severity === "normal") {
    return item.severity;
  }
  if (item.kind === "connector_auth") return "critical";
  if (item.kind === "run_failed" || item.kind === "approval") return "high";
  return "normal";
}

function itemTimestampMs(item: AttentionItem): number {
  const raw = item.created_at || item.updated_at;
  const ts = raw ? new Date(raw).getTime() : 0;
  return Number.isFinite(ts) ? ts : 0;
}

function dedupIdentifier(item: AttentionItem): string {
  return item.dedup_key || item.id || item.item_id;
}

function ownershipPathSegments(item: AttentionItem): PathSegment[] {
  const segments: PathSegment[] = [];
  const rootLabel = item.is_personal ? "个人空间" : item.org_name?.trim() || "组织空间";
  const rootKey = `org:${item.org_id || item.tenant_id || (item.is_personal ? "personal" : "default")}`;
  segments.push({ key: rootKey, label: rootLabel, level: "org" });

  if (item.project_id) {
    segments.push({
      key: `proj:${item.project_id}`,
      label: item.project_name?.trim() || "未命名项目",
      level: "project",
    });
  }

  if (item.group_id) {
    segments.push({
      key: `grp:${item.group_id}`,
      label: item.group_name?.trim() || "协作群聊",
      level: "group",
    });
  }

  if (item.agent_id || item.agent_name) {
    segments.push({
      key: `agt:${item.agent_id || item.agent_name}`,
      label: item.agent_name?.trim() || "协作 Agent",
      level: "agent",
    });
  } else if (item.workflow_id && !item.group_id) {
    segments.push({
      key: `wf:${item.workflow_id}`,
      label: item.workflow_name?.trim() || item.title?.trim() || "工作流",
      level: "workflow",
    });
  }

  return segments;
}

interface MutableNode {
  id: string;
  label: string;
  level: AttentionTreeGroupNode["level"];
  children: Map<string, MutableNode>;
  items: AttentionItem[];
  uniqueKeys: Set<string>;
}

function finalizeNode(node: MutableNode): AttentionTreeGroupNode {
  const children = [...node.children.values()].map(finalizeNode);
  const directItems = [...node.items].sort((a, b) => {
    const s = SEVERITY_RANK[resolveItemSeverity(a)] - SEVERITY_RANK[resolveItemSeverity(b)];
    if (s !== 0) return s;
    return itemTimestampMs(a) - itemTimestampMs(b);
  });

  // Single-child path compression: merge single child into breadcrumb chain unless this is the root holding leaf items directly
  let compressedLabel = node.label;
  let compressedBreadcrumbs = [node.label];
  let activeChildren = children;
  let activeItems = directItems;
  let activeId = node.id;
  let activeLevel = node.level;

  while (
    activeItems.length === 0 &&
    activeChildren.length === 1 &&
    (activeChildren[0].children.length > 0 || activeChildren[0].items.length > 0)
  ) {
    const only = activeChildren[0];
    // Keep top org node distinct when compressing deeper project/group/agent hops, or merge directly into concise breadcrumb
    compressedBreadcrumbs = [...compressedBreadcrumbs, ...only.breadcrumbLabels];
    compressedLabel = compressedBreadcrumbs.join(" / ");
    activeId = only.id;
    activeLevel = only.level;
    activeChildren = only.children;
    activeItems = only.items;
  }

  // Compute aggregate urgency & oldest waiting timestamp
  let maxRank = 2;
  let maxSeverity: AttentionSeverity = "normal";
  let oldest = Number.POSITIVE_INFINITY;

  for (const it of activeItems) {
    const sev = resolveItemSeverity(it);
    const rank = SEVERITY_RANK[sev];
    if (rank < maxRank) {
      maxRank = rank;
      maxSeverity = sev;
    }
    const ts = itemTimestampMs(it);
    if (ts > 0 && ts < oldest) oldest = ts;
  }
  for (const ch of activeChildren) {
    const rank = SEVERITY_RANK[ch.maxSeverity];
    if (rank < maxRank) {
      maxRank = rank;
      maxSeverity = ch.maxSeverity;
    }
    if (ch.oldestCreatedAt > 0 && ch.oldestCreatedAt < oldest) {
      oldest = ch.oldestCreatedAt;
    }
  }

  activeChildren.sort((a, b) => {
    const s = SEVERITY_RANK[a.maxSeverity] - SEVERITY_RANK[b.maxSeverity];
    if (s !== 0) return s;
    return a.oldestCreatedAt - b.oldestCreatedAt;
  });

  return {
    id: activeId,
    label: compressedLabel,
    breadcrumbLabels: compressedBreadcrumbs,
    level: activeLevel,
    count: node.uniqueKeys.size,
    maxSeverity,
    oldestCreatedAt: Number.isFinite(oldest) ? oldest : 0,
    children: activeChildren,
    items: activeItems,
  };
}

/**
 * Build a deduplicated, urgency-sorted, path-compressed tree of blocking attention items.
 * Tree grouping is strictly visual aggregation and never mutates underlying RBAC visibility.
 */
export function buildAttentionTree(items: readonly AttentionItem[]): AttentionTreeGroupNode[] {
  const roots = new Map<string, MutableNode>();
  const globalSeen = new Set<string>();

  for (const item of items) {
    if (item.kind === "run_failed" && item.type === undefined) {
      // Preserve legacy test filtering behavior when caller passes mocked un-typed run_failed? No:
      // in Attention Center, execution_failed typed items come from persisted backend blocking events;
      // filter out legacy noise only if status explicitly non-open.
    }
    if (item.status && item.status !== "open") continue;

    const uid = dedupIdentifier(item);
    if (globalSeen.has(uid)) continue;
    globalSeen.add(uid);

    const path = ownershipPathSegments(item);
    let cursorMap = roots;
    let cursorNode: MutableNode | null = null;
    let prefix = "";

    for (const seg of path) {
      prefix = prefix ? `${prefix}>${seg.key}` : seg.key;
      let next = cursorMap.get(seg.key);
      if (!next) {
        next = {
          id: prefix,
          label: seg.label,
          level: seg.level,
          children: new Map(),
          items: [],
          uniqueKeys: new Set(),
        };
        cursorMap.set(seg.key, next);
      }
      next.uniqueKeys.add(uid);
      cursorNode = next;
      cursorMap = next.children;
    }

    if (cursorNode) {
      cursorNode.items.push(item);
    }
  }

  const result = [...roots.values()].map(finalizeNode);
  result.sort((a, b) => {
    const s = SEVERITY_RANK[a.maxSeverity] - SEVERITY_RANK[b.maxSeverity];
    if (s !== 0) return s;
    return a.oldestCreatedAt - b.oldestCreatedAt;
  });
  return result;
}
