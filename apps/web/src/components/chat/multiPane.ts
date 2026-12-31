"use client";

export type WorkspacePaneTarget =
  | { kind: "chat-new" }
  | { kind: "chat"; conversationId: string; branchId: string | null }
  | { kind: "group"; groupId: string };

export interface WorkspacePane {
  paneId: string;
  target: WorkspacePaneTarget;
  isPrimary?: boolean;
}

export const PRIMARY_PANE_ID = "primary";
export const MIN_PANE_WIDTH_PX = 310;
export const MAX_PANES_FULLSCREEN = 3;
export const MAX_PANES_WITH_PREVIEW = 2;

export function paneTargetIdentity(target: WorkspacePaneTarget): string | null {
  if (target.kind === "chat") return `chat:${target.conversationId}:${target.branchId ?? ""}`;
  if (target.kind === "group") return `group:${target.groupId}`;
  return null;
}

/**
 * Compute adaptive maximum simultaneous chat/group windows:
 * - Fullscreen / wide desktop with no file/side preview drawer: up to 3 windows
 * - When a file preview drawer (or any right side drawer) is open: at most 2 windows
 * - Narrower viewports automatically step down so every visible pane stays >= 310px wide
 */
export function computeMaxVisiblePanes(
  availableWidth: number,
  hasPreviewDrawer: boolean,
  isCompactViewport: boolean,
): 1 | 2 | 3 {
  if (isCompactViewport) return 1;
  const drawerCap: 2 | 3 = hasPreviewDrawer ? MAX_PANES_WITH_PREVIEW : MAX_PANES_FULLSCREEN;
  if (availableWidth <= 0) return drawerCap;
  const widthCap =
    availableWidth >= MIN_PANE_WIDTH_PX * 3
      ? 3
      : availableWidth >= MIN_PANE_WIDTH_PX * 2
        ? 2
        : 1;
  return Math.min(drawerCap, widthCap) as 1 | 2 | 3;
}

/**
 * Select which panes are visible under the current adaptive cap while preserving
 * the user's focused pane and keeping any overflow panes safely parked in `hidden`.
 */
export function selectVisiblePanes(
  allPanes: readonly WorkspacePane[],
  focusedPaneId: string | null,
  maxVisible: 1 | 2 | 3,
): { visible: WorkspacePane[]; hidden: WorkspacePane[] } {
  if (allPanes.length <= maxVisible) {
    return { visible: [...allPanes], hidden: [] };
  }
  const visible = allPanes.slice(0, maxVisible);
  const hidden = allPanes.slice(maxVisible);
  if (focusedPaneId && !visible.some((p) => p.paneId === focusedPaneId)) {
    const focusedIndex = hidden.findIndex((p) => p.paneId === focusedPaneId);
    if (focusedIndex >= 0) {
      const [focusedPane] = hidden.splice(focusedIndex, 1);
      const displaced = visible.pop()!;
      visible.push(focusedPane);
      hidden.unshift(displaced);
    }
  }
  return { visible, hidden };
}

let paneSeq = 0;

export function makeExtraPaneId(): string {
  paneSeq += 1;
  return `pane_${Date.now().toString(36)}_${paneSeq}`;
}

/**
 * Open a chat or group target into the multi-pane list.
 * Deduplicates existing conversations/groups; respects `maxTotal` (2 with preview drawer, 3 fullscreen).
 */
export function openSplitPane(
  extraPanes: readonly WorkspacePane[],
  primaryTarget: WorkspacePaneTarget,
  nextTarget: WorkspacePaneTarget,
  maxTotal: 1 | 2 | 3,
  focusedPaneId: string | null,
): {
  extraPanes: WorkspacePane[];
  focusedPaneId: string;
  reused: boolean;
  replaced: boolean;
} {
  const nextId = paneTargetIdentity(nextTarget);
  if (nextId) {
    if (paneTargetIdentity(primaryTarget) === nextId) {
      return {
        extraPanes: [...extraPanes],
        focusedPaneId: PRIMARY_PANE_ID,
        reused: true,
        replaced: false,
      };
    }
    const existing = extraPanes.find((p) => paneTargetIdentity(p.target) === nextId);
    if (existing) {
      return {
        extraPanes: [...extraPanes],
        focusedPaneId: existing.paneId,
        reused: true,
        replaced: false,
      };
    }
  }

  const maxExtra = Math.max(0, maxTotal - 1);
  if (maxExtra === 0) {
    return {
      extraPanes: [...extraPanes],
      focusedPaneId: PRIMARY_PANE_ID,
      reused: false,
      replaced: false,
    };
  }

  const created: WorkspacePane = {
    paneId: makeExtraPaneId(),
    target: nextTarget,
  };

  if (extraPanes.length < maxExtra) {
    return {
      extraPanes: [...extraPanes, created],
      focusedPaneId: created.paneId,
      reused: false,
      replaced: false,
    };
  }

  // At capacity: replace the rightmost non-focused extra pane (or last extra pane).
  const nextList = [...extraPanes];
  let replaceIdx = nextList.length - 1;
  if (focusedPaneId && nextList[replaceIdx]?.paneId === focusedPaneId && nextList.length > 1) {
    replaceIdx = nextList.length - 2;
  }
  nextList[replaceIdx] = created;
  return {
    extraPanes: nextList,
    focusedPaneId: created.paneId,
    reused: false,
    replaced: true,
  };
}
