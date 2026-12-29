"use client";

import { create } from "zustand";

import type { CitationRef } from "@/components/citation/types";
import type { ArtifactItem, AuthSession, PendingInteraction, RunTraceItem } from "@/lib/api";

export interface ComposerAttachment {
  localId: string;
  fileId?: string;
  filename: string;
  contentType: string;
  sizeBytes: number;
  previewUrl?: string;
  status: "uploading" | "ready" | "error";
  error?: string;
  rawFile?: File;
  upload?: AbortController;
}

export interface BranchRun {
  // Active run Level 0/1 state
  activeRunId: string | null;
  activeRunStatus: string | null;
  streamingText: string;
  activitySummary: string;
  activityPhase: string;
  pendingInteraction: PendingInteraction | null;
  errorMessage: string | null;
  retrying: boolean;

  liveTrace: RunTraceItem[];
}

export const emptyRun: BranchRun = {
  activeRunId: null,
  activeRunStatus: null,
  streamingText: "",
  activitySummary: "",
  activityPhase: "thinking",
  pendingInteraction: null,
  errorMessage: null,
  retrying: false,
  liveTrace: [],
};

export type WorkspaceViewKind = "chat" | "library" | "projects" | "groups" | "group" | "workflows" | "workflow";

interface WorkspaceState {
  session: AuthSession | null;
  activeView: WorkspaceViewKind;
  activeConversationId: string | null;
  activeBranchId: string | null;
  selectedModelId: string;

  runs: Record<string, BranchRun>;
  attachments: ComposerAttachment[];

  // Optional Right Inspector (closed by default per Attention Management spec)
  inspectedArtifact: ArtifactItem | null;
  inspectedCitation: { active: CitationRef; siblings: CitationRef[]; nonce: number } | null;

  setSession: (session: AuthSession) => void;
  clearSession: () => void;
  setActiveView: (view: WorkspaceViewKind) => void;
  setActiveConversation: (conversationId: string | null, branchId: string | null, preserveDraft?: boolean) => void;
  setSelectedModelId: (modelId: string) => void;

  beginRun: (branch: string, run: string) => void;
  patchRun: (branch: string, run: string, update: (current: BranchRun) => Partial<BranchRun>) => void;

  addAttachment: (att: ComposerAttachment) => void;
  updateAttachment: (localId: string, patch: Partial<ComposerAttachment>) => void;
  removeAttachment: (localId: string) => void;
  clearAttachments: () => void;

  setInspectedArtifact: (artifact: ArtifactItem | null) => void;
  setInspectedCitation: (active: CitationRef | null, siblings?: CitationRef[]) => void;
}

function releaseAttachment(item: ComposerAttachment) {
  item.upload?.abort();
  if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  session: null,
  activeView: "chat",
  activeConversationId: null,
  activeBranchId: null,
  selectedModelId: "default",

  runs: {},
  attachments: [],
  inspectedArtifact: null,
  inspectedCitation: null,

  setSession: (session) =>
    set((state) => {
      if (!state.session) {
        return { session };
      }
      const sameIdentity =
        Boolean(session) &&
        session!.tenantId === state.session.tenantId &&
        session!.principalId === state.session.principalId;
      if (sameIdentity) return { session };
      state.attachments.forEach(releaseAttachment);
      return {
        session,
        activeConversationId: null,
        activeBranchId: null,
        runs: {},
        attachments: [],
        inspectedArtifact: null,
        inspectedCitation: null,
      };
    }),
  clearSession: () =>
    set((state) => {
      state.attachments.forEach(releaseAttachment);
      return {
        session: null,
        activeView: "chat",
        activeConversationId: null,
        activeBranchId: null,
        runs: {},
        attachments: [],
        inspectedArtifact: null,
        inspectedCitation: null,
      };
    }),
  setActiveView: (activeView) => set({ activeView, inspectedArtifact: null, inspectedCitation: null }),
  setActiveConversation: (activeConversationId, activeBranchId, preserveDraft = false) =>
    set((state) => {
      if (!preserveDraft) state.attachments.forEach(releaseAttachment);
      return {
        attachments: preserveDraft ? state.attachments : [],
        activeView: "chat",
        activeConversationId,
        activeBranchId,
        inspectedArtifact: null,
        inspectedCitation: null,
      };
    }),
  setSelectedModelId: (selectedModelId) => set({ selectedModelId }),

  beginRun: (branch, run) => set(({ runs }) => {
    if (runs[branch]?.activeRunId === run) return {};
    return { runs: { ...runs, [branch]: {
      ...emptyRun, activeRunId: run, activeRunStatus: "RUNNING", activitySummary: "正在准备执行环境",
    } } };
  }),
  patchRun: (branch, run, update) => set(({ runs }) => {
    const current = runs[branch];
    if (current?.activeRunId !== run) return {};
    return { runs: { ...runs, [branch]: { ...current, ...update(current) } } };
  }),

  addAttachment: (att) => set((s) => ({ attachments: [...s.attachments, att] })),
  updateAttachment: (localId, patch) =>
    set((s) => ({
      attachments: s.attachments.map((a) => (a.localId === localId ? { ...a, ...patch } : a)),
    })),
  removeAttachment: (localId) =>
    set((s) => {
      const target = s.attachments.find((a) => a.localId === localId);
      if (target) releaseAttachment(target);
      return { attachments: s.attachments.filter((a) => a.localId !== localId) };
    }),
  clearAttachments: () =>
    set((s) => {
      s.attachments.forEach(releaseAttachment);
      return { attachments: [] };
    }),

  setInspectedArtifact: (inspectedArtifact) =>
    set({ inspectedArtifact, ...(inspectedArtifact ? { inspectedCitation: null } : {}) }),
  setInspectedCitation: (active, siblings = []) =>
    set((state) => ({
      inspectedCitation: active
        ? {
            active,
            siblings: siblings.length ? siblings : [active],
            nonce: (state.inspectedCitation?.nonce ?? 0) + 1,
          }
        : null,
      ...(active ? { inspectedArtifact: null } : {}),
    })),
}));
