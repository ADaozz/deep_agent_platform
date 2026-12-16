"use client";

import { create } from "zustand";

export type AttentionCenterTab = "attention" | "activity";

export interface PersistedAnchor {
  edge: "left" | "right";
  /** Vertical offset fraction inside viewport [0.05, 0.92] so window resize never leaves trigger off-screen. */
  yRatio: number;
}

const ANCHOR_STORAGE_KEY = "dap.attention.anchor.v1";

function loadAnchor(): PersistedAnchor {
  if (typeof window === "undefined") return { edge: "right", yRatio: 0.88 };
  try {
    const raw = window.localStorage.getItem(ANCHOR_STORAGE_KEY);
    if (!raw) return { edge: "right", yRatio: 0.88 };
    const parsed = JSON.parse(raw) as Partial<PersistedAnchor>;
    const edge = parsed.edge === "left" ? "left" : "right";
    const yRatio =
      typeof parsed.yRatio === "number" && Number.isFinite(parsed.yRatio)
        ? Math.min(0.94, Math.max(0.06, parsed.yRatio))
        : 0.88;
    return { edge, yRatio };
  } catch {
    return { edge: "right", yRatio: 0.88 };
  }
}

function saveAnchor(anchor: PersistedAnchor): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(ANCHOR_STORAGE_KEY, JSON.stringify(anchor));
  } catch {
    // Ignore storage quota errors
  }
}

interface AttentionCenterUiState {
  isOpen: boolean;
  activeTab: AttentionCenterTab;
  anchor: PersistedAnchor;
  collapsedNodeIds: Record<string, boolean>;
  identityKey: string | null;

  openPanel: (blockingCount: number) => void;
  closePanel: () => void;
  togglePanel: (blockingCount: number) => void;
  setActiveTab: (tab: AttentionCenterTab) => void;
  setAnchor: (anchor: PersistedAnchor) => void;
  toggleTreeNode: (nodeId: string) => void;
  syncIdentity: (principalId: string | null, tenantId: string | null) => void;
}

export const useAttentionStore = create<AttentionCenterUiState>((set, get) => ({
  isOpen: false,
  activeTab: "activity",
  anchor: loadAnchor(),
  collapsedNodeIds: {},
  identityKey: null,

  openPanel: (blockingCount) =>
    set({
      isOpen: true,
      activeTab: blockingCount > 0 ? "attention" : "activity",
    }),

  closePanel: () => set({ isOpen: false }),

  togglePanel: (blockingCount) => {
    if (get().isOpen) {
      set({ isOpen: false });
    } else {
      set({
        isOpen: true,
        activeTab: blockingCount > 0 ? "attention" : "activity",
      });
    }
  },

  setActiveTab: (activeTab) => set({ activeTab }),

  setAnchor: (anchor) => {
    const safe: PersistedAnchor = {
      edge: anchor.edge === "left" ? "left" : "right",
      yRatio: Math.min(0.94, Math.max(0.06, anchor.yRatio)),
    };
    saveAnchor(safe);
    set({ anchor: safe });
  },

  toggleTreeNode: (nodeId) =>
    set((state) => ({
      collapsedNodeIds: {
        ...state.collapsedNodeIds,
        [nodeId]: !state.collapsedNodeIds[nodeId],
      },
    })),

  syncIdentity: (principalId, tenantId) => {
    const nextPrincipal = principalId ?? "";
    const curKey = get().identityKey ?? "";
    const prevPrincipal = curKey.split(":")[0] ?? "";
    const nextKey = principalId ? `${principalId}:${tenantId ?? ""}` : null;
    if (curKey === (nextKey ?? "")) return;
    if (prevPrincipal && prevPrincipal !== nextPrincipal) {
      // Switching user account resets ephemeral panel & collapsed state cleanly
      set({
        identityKey: nextKey,
        isOpen: false,
        activeTab: "activity",
        collapsedNodeIds: {},
      });
    } else {
      set({ identityKey: nextKey });
    }
  },
}));
