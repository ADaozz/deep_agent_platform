"use client";

import { useWorkflowDeletion } from "./useWorkflowDeletion";
import { workflowQueries } from "./workflowQueries";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  Bot,
  Code2,
  Loader2,
  Lock,
  PanelLeftClose,
  Settings2,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import { AttachmentMenuButton, AttachmentTray } from "@/components/chat/AttachmentTray";
import { RunTrace } from "@/components/chat/RunTrace";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import type { CitationRef } from "@/components/citation/types";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { AiStatus } from "@/components/ui/ai-status";
import { ModelPicker, type PickerModel } from "@/components/ui/model-picker";
import { PromptBox, type PromptEffort } from "@/components/ui/prompt-box";
import { ScrollToBottomButton } from "@/components/ui/scroll-to-bottom-button";
import { StreamingResponse } from "@/components/ui/streaming-response";
import {
  type AuthSession,
  type HumanInputPrompt,
  type PresentationEventEnvelope,
  type WorkflowVersionItem,
  applyPresentationEventToTrace,
  fetchBranchRuns,
  fetchMessages,
  sendRunCommand,
  startRun,
  streamRunPresentationEvents,
  submitHumanInput,
  uploadLibraryFile,
  workflowsApi,
} from "@/lib/api";
import { type ComposerAttachment, emptyRun, useWorkspaceStore } from "@/lib/store";
import type { WorkflowLegacyOverlay, WorkflowWorkspaceTab } from "@/lib/navigation";
import {
  WorkflowCanvasDrawer,
  type WorkflowDesignSessionState,
} from "./WorkflowCanvasDrawer";
import { WorkflowApiTabView } from "./WorkflowApiTabView";
import { WorkflowRunsTabView } from "./WorkflowRunsTabView";
import { WorkflowSettingsTabView } from "./WorkflowSettingsTabView";
import { WorkflowVersionStatus } from "./WorkflowUsage";
import { WorkflowTopToolbar } from "./WorkflowTopToolbar";
import { buildWorkflowValidationSummary } from "./workflowValidation";
import {
  encodeWorkflowNodeRefs,
  parseWorkflowNodeRefs,
  WorkflowNodeRefChip,
  type ReferencedWorkflowNode,
} from "./WorkflowNodeContextMenu";
import { WorkflowPromptBlock, parseWorkflowPromptIntent } from "./WorkflowPromptBlock";

function isForbiddenError(err: unknown): boolean {
  if (!err) return false;
  const msg = err instanceof Error ? err.message : String(err);
  return /\b403\b|forbidden|permission|权限/i.test(msg);
}

const SUGGESTIONS = [
  { label: "拆为多节点并加人工确认", prompt: "帮我拆解成多节点并在发布前加入人工确认节点" },
  { label: "按结果添加条件分支", prompt: "增加条件分支，根据分析结果走不同输出路径" },
] as const;

export function WorkflowDetailView({
  session,
  workflowId,
  pickerModels = [{ id: "default", name: "默认模型", provider: "Deep Agent" }],
  activeTab: controlledTab,
  initialOverlay = null,
  initialRunId = null,
  initialNodeId = null,
  initialVersionId = null,
  initialPrompt = null,
  onConsumeInitialPrompt,
  onNavigateTab,
  isPinned,
  onTogglePin,
  onBackToList,
  onSelectCitation,
  onFocusChange,
  onWorkflowChanged,
}: {
  session: AuthSession;
  workflowId: string;
  pickerModels?: PickerModel[];
  activeTab?: WorkflowWorkspaceTab;
  initialOverlay?: WorkflowLegacyOverlay | null;
  initialRunId?: string | null;
  initialNodeId?: string | null;
  initialVersionId?: string | null;
  initialPrompt?: string | null;
  onConsumeInitialPrompt?: () => void;
  onNavigateTab?: (tab: WorkflowWorkspaceTab, opts?: { runId?: string | null; nodeId?: string | null }) => void;
  isPinned: boolean;
  onTogglePin: () => void;
  onBackToList: () => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
  onFocusChange?: (focus: boolean) => void;
  onWorkflowChanged?: () => void;
}) {
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const { selectedModelId, setSelectedModelId, runs, beginRun, patchRun } =
    useWorkspaceStore();

  const [localTab, setLocalTab] = useState<WorkflowWorkspaceTab>(() =>
    controlledTab ?? (initialRunId ? "runs" : "design"),
  );
  const currentTab: WorkflowWorkspaceTab = controlledTab ?? localTab;
  const [selectedRunIdState, setSelectedRunIdState] = useState<string | null>(initialRunId);
  const [selectedNodeIdState, setSelectedNodeIdState] = useState<string | null>(initialNodeId);
  const [selectedApiVersionId, setSelectedApiVersionId] = useState<string | null>(null);
  const [apiModalOpen, setApiModalOpen] = useState<boolean>(initialOverlay === "api");
  const [settingsModalOpen, setSettingsModalOpen] = useState<boolean>(initialOverlay === "settings");
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const { requestDelete, deletingId, deletedId } = useWorkflowDeletion(session, setDeleteError);
  const [archiveBusy, setArchiveBusy] = useState<boolean>(false);
  const [pendingCanvasPanel, setPendingCanvasPanel] = useState<"debug" | "state" | "env" | null>(() =>
    initialOverlay === "debug" ? "debug" : null,
  );
  const [designSession, setDesignSession] = useState<WorkflowDesignSessionState | null>(null);
  const [viewingVersion, setViewingVersion] = useState<WorkflowVersionItem | null>(null);

  useEffect(() => {
    setSelectedRunIdState(initialRunId);
  }, [initialRunId]);
  useEffect(() => {
    setSelectedNodeIdState(initialNodeId);
  }, [initialNodeId]);
  useEffect(() => {
    if (initialOverlay === "api") setApiModalOpen(true);
    else if (initialOverlay === "settings") setSettingsModalOpen(true);
    else if (initialOverlay === "debug") setPendingCanvasPanel("debug");
  }, [initialOverlay]);

  useEffect(() => {
    if (!apiModalOpen && !settingsModalOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setApiModalOpen(false);
        setSettingsModalOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [apiModalOpen, settingsModalOpen]);

  const openApiOverlay = useCallback((versionId?: string | null) => {
    if (versionId !== undefined) setSelectedApiVersionId(versionId);
    setSettingsModalOpen(false);
    setApiModalOpen(true);
  }, []);

  const openSettingsOverlay = useCallback(() => {
    setApiModalOpen(false);
    setSettingsModalOpen(true);
  }, []);

  const navigateTab = useCallback(
    (nextTab: WorkflowWorkspaceTab, opts?: { runId?: string | null; nodeId?: string | null }) => {
      if (opts?.runId !== undefined) setSelectedRunIdState(opts.runId);
      if (opts?.nodeId !== undefined) setSelectedNodeIdState(opts.nodeId);
      if (onNavigateTab) {
        onNavigateTab(nextTab, {
          runId: opts?.runId !== undefined ? opts.runId : nextTab === "runs" ? selectedRunIdState : null,
          nodeId: opts?.nodeId !== undefined ? opts.nodeId : null,
        });
      } else {
        setLocalTab(nextTab);
      }
    },
    [onNavigateTab, selectedRunIdState],
  );

  const [floatingChatOpen, setFloatingChatOpen] = useState(() => Boolean(initialPrompt));
  const [statusHost, setStatusHost] = useState<HTMLDivElement | null>(null);
  const [actionHost, setActionHost] = useState<HTMLDivElement | null>(null);
  const [draftPending, setDraftPending] = useState(false);
  const workspace = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = workspace.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, [actionHost, currentTab]);
  useEffect(() => {
    onFocusChange?.(false);
    return () => onFocusChange?.(false);
  }, [onFocusChange]);
  const tightCanvas = width > 0 && width < 760;
  const showCanvas = true;
  const floatingPanelWidth = width > 0 ? Math.min(400, Math.max(260, Math.min(360, width - 24))) : 360;
  const leftOverlayInset = floatingChatOpen && !tightCanvas ? floatingPanelWidth + 24 : 0;
  const topLeftInset = floatingChatOpen ? (tightCanvas ? 12 : floatingPanelWidth + 24) : 64;
  const [topBannerHeight, setTopBannerHeight] = useState(0);
  const [promptInput, setPromptInput] = useState("");
  const [wfAttachments, setWfAttachments] = useState<ComposerAttachment[]>([]);
  const [referencedNodes, setReferencedNodes] = useState<ReferencedWorkflowNode[]>([]);
  const promptInputRef = useRef<HTMLTextAreaElement>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [interactionBusy, setInteractionBusy] = useState(false);
  const [interactionError, setInteractionError] = useState<string | null>(null);
  const [interactionReceipt, setInteractionReceipt] = useState<string | null>(null);
  const [isAwayFromBottom, setIsAwayFromBottom] = useState(false);

  const [threadBinding, setThreadBinding] = useState<{ conversationId: string; branchId: string } | null>(null);
  const streamRef = useRef<{ runId: string; ctrl: AbortController } | null>(null);
  const lastSeqRef = useRef<Record<string, number>>({});
  const scrollRef = useRef<HTMLDivElement>(null);
  const initialPromptSentRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      streamRef.current?.ctrl.abort();
      streamRef.current = null;
    };
  }, [workflowId]);

  const {
    data: workflow,
    isLoading: wfLoading,

    error: wfErrObj,
    refetch: refetchWorkflow,
  } = useQuery({
    ...workflowQueries(session, workflowId).detail,
    enabled: deletingId !== workflowId && deletedId !== workflowId,
  });

  // Ensure a dedicated, group-isolated conversation for this workflow workspace (preserves conversation branch behavior).
  useEffect(() => {
    if (!workflow) return;
    const ctrl = new AbortController();
    setThreadBinding(null);
    workflowsApi(session)
      .ensureConversation(workflowId, ctrl.signal)
      .then((res) => {
        if (!ctrl.signal.aborted) {
          setThreadBinding({ conversationId: res.conversation_id, branchId: res.branch_id });
        }
      })
      .catch(() => {
        // Read-only viewers without write permission can still inspect canvas & runs.
      });
    return () => {
      ctrl.abort();
    };
  }, [session, workflowId, workflow?.workflow_id]);

  // Abort any streaming chat SSE cleanly when leaving the Design tab
  useEffect(() => {
    if (currentTab !== "design" && streamRef.current) {
      streamRef.current.ctrl.abort();
      streamRef.current = null;
    }
  }, [currentTab]);

  const runsHeaderValidation = useMemo(() => {
    const dslForCheck = designSession?.dsl ?? workflow?.draft_dsl;
    if (!dslForCheck) return undefined;
    return buildWorkflowValidationSummary(dslForCheck, workflow?.validation?.issues, Boolean(designSession?.dirty));
  }, [designSession?.dsl, designSession?.dirty, workflow?.draft_dsl, workflow?.validation?.issues]);

  const branchId = threadBinding?.branchId ?? null;
  const conversationId = threadBinding?.conversationId ?? null;
  const isPermissionReadOnly = workflow?.can_edit === false;
  const isVersionReadOnly = Boolean(viewingVersion);
  const isAiReadOnly = Boolean(workflow?.archived) || isPermissionReadOnly || isVersionReadOnly;

  useEffect(() => {
    if (isAiReadOnly) {
      setReferencedNodes([]);
    }
  }, [isAiReadOnly]);

  const { data: messages = [], isLoading: messagesLoading } = useQuery({
    queryKey: ["messages", branchId],
    queryFn: () => fetchMessages(session, branchId!),
    enabled: Boolean(branchId),
  });

  const branchRun = (branchId && runs[branchId]) || emptyRun;
  const { activeRunId, activeRunStatus, streamingText, activitySummary, pendingInteraction, liveTrace } = branchRun;
  const isRunning =
    activeRunStatus === "QUEUED" ||
    activeRunStatus === "PREPARING" ||
    activeRunStatus === "RECOVERING" ||
    activeRunStatus === "RUNNING";
  const needsUserAttention =
    activeRunStatus === "WAITING_INPUT" ||
    Boolean(pendingInteraction);

  // Auto-expand the collapsed floating AI panel whenever Agent requests human input
  useEffect(() => {
    if (showCanvas && needsUserAttention && !floatingChatOpen) {
      setFloatingChatOpen(true);
    }
  }, [showCanvas, needsUserAttention, floatingChatOpen]);

  useEffect(() => {
    if (!isRunning) return;
    const timer = window.setInterval(() => void refetchWorkflow({ cancelRefetch: false }), 2500);
    return () => window.clearInterval(timer);
  }, [isRunning, refetchWorkflow]);

  const refreshWorkflowSurface = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflow-runs", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflow-schedules", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
    void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
    onWorkflowChanged?.();
  }, [onWorkflowChanged, queryClient, session.tenantId, workflowId]);

  const subscribeToRun = useCallback(
    (runId: string, targetBranchId: string) => {
      if (streamRef.current?.runId === runId && !streamRef.current.ctrl.signal.aborted) return;
      streamRef.current?.ctrl.abort();
      const ctrl = new AbortController();
      streamRef.current = { runId, ctrl };

      const handleEvent = (evt: PresentationEventEnvelope) => {
        if (ctrl.signal.aborted || evt.run_id !== runId || evt.branch_id !== targetBranchId) return;
        lastSeqRef.current[runId] = evt.sequence;
        if (evt.event_type === "MessageDelta") {
          const chunk = String(evt.payload.text ?? "");
          const didReset = Boolean(evt.payload.reset);
          patchRun(targetBranchId, runId, (cur) => ({
            streamingText: didReset ? chunk : cur.streamingText + chunk,
            ...(chunk ? { activitySummary: "正在生成回复", activityPhase: "writing" } : {}),
          }));
        } else if (evt.event_type === "ThinkingDelta") {
          patchRun(targetBranchId, runId, (cur) => ({
            liveTrace: applyPresentationEventToTrace(cur.liveTrace, evt),
          }));
        } else if (evt.event_type === "ActivitySummaryUpdated") {
          patchRun(targetBranchId, runId, (cur) => ({
            activitySummary: String(evt.payload.summary ?? ""),
            activityPhase: String(evt.payload.phase ?? "thinking"),
            liveTrace: applyPresentationEventToTrace(cur.liveTrace, evt),
          }));
        } else if (evt.event_type === "HumanInputRequired") {
          setInteractionReceipt(null);
          setInteractionError(null);
          patchRun(targetBranchId, runId, () => ({
            activeRunStatus: "WAITING_INPUT",
            pendingInteraction: {
              kind: "human_input",
              prompt: (evt.payload.prompt as HumanInputPrompt) ?? {},
            },
          }));
        } else if (evt.event_type === "RunStateChanged") {
          patchRun(targetBranchId, runId, () => ({
            activeRunStatus: String(evt.payload.status ?? "RUNNING"),
          }));
        } else if (evt.event_type === "RunCompleted") {
          streamRef.current = null;
          const finalStatus = String(evt.payload.status ?? "COMPLETED");
          patchRun(targetBranchId, runId, () => ({ activeRunStatus: finalStatus, pendingInteraction: null }));
          const refreshMsgs = queryClient.refetchQueries({ queryKey: ["messages", targetBranchId] });
          refreshWorkflowSurface();
          if (finalStatus === "COMPLETED") {
            void refreshMsgs.finally(() => patchRun(targetBranchId, runId, () => emptyRun));
          }
        }
      };

      void streamRunPresentationEvents(session, runId, handleEvent, ctrl.signal, lastSeqRef.current[runId] ?? 0).catch(
        () => {
          if (!ctrl.signal.aborted) setSendError("流式连接中断，可刷新恢复。");
        },
      );
    },
    [patchRun, queryClient, refreshWorkflowSurface, session],
  );

  // Reconnect if returning to a workflow workspace with an active background run
  useEffect(() => {
    if (!branchId || !conversationId) return;
    let cancelled = false;
    fetchBranchRuns(session, branchId)
      .then((branchRuns) => {
        if (cancelled || streamRef.current) return;
        const latest = branchRuns[0];
        if (!latest) return;
        if (
          ["QUEUED", "PREPARING", "RECOVERING", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "PAUSED"].includes(
            latest.status,
          )
        ) {
          beginRun(branchId, latest.run_id);
          patchRun(branchId, latest.run_id, () => ({
            activeRunStatus: latest.status,
            pendingInteraction: latest.pending_interaction,
          }));
          if (["QUEUED", "PREPARING", "RECOVERING", "RUNNING"].includes(latest.status)) {
            subscribeToRun(latest.run_id, branchId);
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [session, branchId, conversationId, beginRun, patchRun, subscribeToRun]);

  const uploadSingleFile = useCallback(
    async (file: File, existingLocalId?: string) => {
      const localId = existingLocalId ?? `wf_att_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const upload = new AbortController();
      if (existingLocalId) {
        setWfAttachments((prev) =>
          prev.map((a) => (a.localId === localId ? { ...a, status: "uploading", error: undefined, upload } : a)),
        );
      } else {
        setWfAttachments((prev) => [
          ...prev,
          {
            localId,
            filename: file.name,
            contentType: file.type || "application/octet-stream",
            sizeBytes: file.size,
            previewUrl: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined,
            upload,
            status: "uploading",
            rawFile: file,
          },
        ]);
      }
      try {
        const uploaded = await uploadLibraryFile(session, file, upload.signal);
        setWfAttachments((prev) =>
          prev.map((a) =>
            a.localId === localId ? { ...a, fileId: uploaded.file_id, status: "ready", upload: undefined } : a,
          ),
        );
      } catch {
        if (upload.signal.aborted) return;
        setWfAttachments((prev) =>
          prev.map((a) =>
            a.localId === localId ? { ...a, status: "error", upload: undefined, error: "上传失败" } : a,
          ),
        );
      }
    },
    [session],
  );

  const handleFilesSelected = useCallback(
    (fileList: FileList | File[]) => {
      Array.from(fileList).forEach((f) => {
        void uploadSingleFile(f);
      });
    },
    [uploadSingleFile],
  );

  const handleOpenLibraryPicker = useCallback(async () => {
    const picked = await modal.open(LibraryPickerModal, { session });
    if (!picked?.length) return;
    setWfAttachments((prev) => [
      ...prev,
      ...picked.map((f) => ({
        localId: `wf_lib_${f.file_id}`,
        fileId: f.file_id,
        filename: f.filename,
        contentType: f.content_type,
        sizeBytes: f.size_bytes,
        status: "ready" as const,
      })),
    ]);
  }, [modal, session]);

  const handleReferenceNode = useCallback(
    (node: ReferencedWorkflowNode) => {
      if (isAiReadOnly) return;
      setFloatingChatOpen(true);
      setReferencedNodes((prev) =>
        prev.some((existing) => existing.id === node.id)
          ? prev.map((existing) => (existing.id === node.id ? node : existing))
          : [...prev, node],
      );
      window.setTimeout(() => {
        promptInputRef.current?.focus();
      }, 40);
    },
    [isAiReadOnly],
  );

  const handleSendInstruction = useCallback(
    async (rawText: string, effort?: PromptEffort) => {
      if (isAiReadOnly) return;
      const clean = rawText.trim();
      const readyIds = wfAttachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if ((!clean && readyIds.length === 0 && referencedNodes.length === 0) || !branchId || !conversationId || sending) return;
      setSending(true);
      setSendError(null);
      const refPrefix = encodeWorkflowNodeRefs(referencedNodes);
      const userBody =
        clean ||
        (referencedNodes.length > 0
          ? "请检查并优化以上引用节点的配置。"
          : "请结合附件内容完善当前工作流。");
      const contextualPrompt = `请针对当前工作流（workflow_id=${workflowId}，名称「${workflow?.name ?? ""}」）完成以下调整，直接更新该工作流草稿，仅用一句话概括改动，不列出工作流 ID 或操作按钮：\n${refPrefix}${userBody}`;
      try {
        const run = await startRun(session, branchId, {
          prompt: contextualPrompt,
          attachment_ids: readyIds,
          model_id: selectedModelId,
          reasoning_effort: effort?.id,
        });
        setWfAttachments([]);
        setReferencedNodes([]);
        void queryClient.invalidateQueries({ queryKey: ["messages", branchId] });
        beginRun(branchId, run.run_id);
        subscribeToRun(run.run_id, branchId);
      } catch (err) {
        setSendError(err instanceof Error ? err.message : "发送失败，请重试");
      } finally {
        setSending(false);
      }
    },
    [
      beginRun,
      branchId,
      conversationId,
      isAiReadOnly,
      queryClient,
      referencedNodes,
      selectedModelId,
      sending,
      session,
      subscribeToRun,
      wfAttachments,
      workflow?.name,
      workflowId,
    ],
  );

  // Auto-submit natural language prompt carried from /workflows creation bar
  useEffect(() => {
    if (!initialPrompt || !branchId || !conversationId || isAiReadOnly) return;
    const key = `${workflowId}:${initialPrompt}`;
    if (initialPromptSentRef.current === key) return;
    initialPromptSentRef.current = key;
    onConsumeInitialPrompt?.();
    void handleSendInstruction(initialPrompt);
  }, [initialPrompt, branchId, conversationId, isAiReadOnly, workflowId, onConsumeInitialPrompt, handleSendInstruction]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
      setIsAwayFromBottom(false);
    }
  }, [messages.length, streamingText]);

  const handleHumanInputSubmit = async (values: Record<string, unknown>, secrets: Record<string, string>) => {
    if (!activeRunId || !branchId || !conversationId || interactionBusy) return;
    setInteractionBusy(true);
    setInteractionError(null);
    try {
      await submitHumanInput(session, activeRunId, values, secrets);
      patchRun(branchId, activeRunId, () => ({ activeRunStatus: "RUNNING", pendingInteraction: null }));
      setInteractionReceipt("已提交补充信息");
      subscribeToRun(activeRunId, branchId);
    } catch {
      setInteractionError("提交失败，请重试");
    } finally {
      setInteractionBusy(false);
    }
  };

  if (deletedId === workflowId) return null;

  if (wfLoading && !workflow) {
    return (
      <div className="grid flex-1 place-items-center text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
      </div>
    );
  }

  if (!workflow) {
    const rawMsg = wfErrObj instanceof Error ? wfErrObj.message : "工作流不存在或无法加载";
    const forbidden = isForbiddenError(wfErrObj);
    return (
      <div
        role="alert"
        data-testid="workflow-detail-error"
        className="flex flex-1 flex-col items-center justify-center px-6 text-center"
      >
        {forbidden ? (
          <ShieldAlert className="size-8 text-muted-foreground/60" />
        ) : (
          <AlertCircle className="size-8 text-rose-500/80" />
        )}
        <p className="mt-3 text-sm font-medium text-foreground">
          {forbidden ? "你没有权限访问此工作流" : "无法打开此工作流"}
        </p>
        <p className="mt-1 max-w-md text-xs text-muted-foreground">{rawMsg}</p>
        <div className="mt-4 flex items-center gap-2">
          <button
            type="button"
            onClick={onBackToList}
            className="rounded-full bg-neutral-900 px-4 py-1.5 text-xs font-medium text-white hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
          >
            返回工作流列表
          </button>
          {!forbidden && (
            <button
              type="button"
              onClick={() => void refetchWorkflow()}
              className="rounded-full border border-border bg-background px-3.5 py-1.5 text-xs text-foreground hover:bg-muted"
            >
              重试
            </button>
          )}
        </div>
      </div>
    );
  }

  const deleteAction = workflow.can_delete === true ? {
    disabledReason: draftPending || designSession?.dirty
      ? "请先保存草稿"
      : promptInput.trim() || wfAttachments.length
        ? "请先处理未发送的消息"
        : sending || isRunning || deletingId
          ? "请等待当前操作完成"
          : undefined,
    onSelect: () => void requestDelete(workflow, () => {
      if (isPinned) onTogglePin();
      onBackToList();
    }),
  } : undefined;

  const handleToggleArchive = async () => {
    if (!workflow || archiveBusy) return;
    if (!workflow.archived) {
      const ok = await modal.confirm({
        title: `归档工作流「${workflow.name}」？`,
        description: "归档后将停止新调用与定时调度，历史运行记录仍可查看，可随时恢复。",
        action: "确认归档",
        destructive: true,
      });
      if (!ok) return;
    }
    setArchiveBusy(true);
    try {
      await workflowsApi(session).archive(workflow.workflow_id, !workflow.archived);
      refreshWorkflowSurface();
    } finally {
      setArchiveBusy(false);
    }
  };

  return (
    <section
      data-testid="workflow-detail-view"
      inert={!!deletingId}
      aria-busy={!!deletingId}
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      {/* Compact Single-Row Top Header: Back + Title + Status + Unified 4-Cluster Toolbar */}
      <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border/60 px-3">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            data-testid="workflow-back-to-list"
            aria-label="返回工作流列表"
            disabled={draftPending}
            onClick={onBackToList}
            className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg px-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
          >
            {deletingId ? <Loader2 className="size-3.5 animate-spin" /> : <ArrowLeft className="size-3.5" />}
            <span className="hidden sm:inline">{deletingId ? "正在删除…" : "工作流"}</span>
          </button>
          <span className="text-muted-foreground/35">/</span>
          <h1 title={workflow.name} className="max-w-[160px] truncate text-sm font-semibold text-foreground sm:max-w-[230px] lg:max-w-[290px]">
            {workflow.name}
          </h1>

          {workflow.archived && (
            <span
              data-testid="workflow-detail-status-badge"
              className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground"
            >
              已归档
            </span>
          )}
          <div
            ref={setStatusHost}
            data-testid="workflow-title-status"
            className="hidden shrink-0 items-center gap-1.5 text-xs lg:flex"
          />
          {currentTab === "design" && !workflow.archived && (
            <WorkflowVersionStatus workflow={workflow} pending={draftPending}
              onOpen={runId => navigateTab("runs", { runId, nodeId: null })} />
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {currentTab === "design" ? (
            <div ref={setActionHost} className="flex shrink-0 items-center gap-1.5 text-xs" />
          ) : (
            <WorkflowTopToolbar
              session={session}
              workflowId={workflowId}
              archived={workflow.archived}
              archiveBusy={archiveBusy}
              deleteAction={deleteAction}
              debugOpen={false}
              runsActive
              envOpen={false}
              variablesOpen={false}
              publishDisabled
              publishDisabledReason="返回编排画布后可发布新版本"
              latestVersionNum={workflow.latest_version_num}
              publishedVersionId={workflow.published_version_id}
              versions={workflow.versions ?? []}
              selectedVersionId={null}
              canRenameVersion={false}
              activeDsl={designSession?.dsl ?? workflow.draft_dsl}
              validationSummary={runsHeaderValidation}
              onToggleDebug={() => {
                setPendingCanvasPanel("debug");
                navigateTab("design");
              }}
              onToggleRuns={() => navigateTab("design")}
              onSelectRun={(rid) => navigateTab("runs", { runId: rid, nodeId: null })}
              onToggleEnvVars={() => {
                setPendingCanvasPanel("env");
                navigateTab("design");
              }}
              onOpenSettings={openSettingsOverlay}
              onToggleVariables={() => {
                setPendingCanvasPanel("state");
                navigateTab("design");
              }}
              onPublish={() => navigateTab("design")}
              onOpenApi={() =>
                openApiOverlay(workflow.published_version_id ?? workflow.versions?.[0]?.version_id ?? null)
              }
              onToggleArchive={() => void handleToggleArchive()}
              onSelectVersion={() => navigateTab("design")}
              onRenameVersion={async () => undefined}
              onOpenVersionApi={(ver) => openApiOverlay(ver.version_id)}
              onFocusNode={(nodeId) => navigateTab("design", { nodeId })}
            />
          )}
        </div>
      </header>
      {deleteError && (
        <div role="alert" className="flex items-center justify-between gap-2 bg-destructive/5 px-4 py-2 text-xs text-destructive">
          {deleteError}
          <button type="button" onClick={() => setDeleteError(null)} aria-label="关闭提示">
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {currentTab === "runs" ? (
        <WorkflowRunsTabView
          session={session}
          workflow={workflow}
          selectedRunId={selectedRunIdState}
          selectedNodeId={selectedNodeIdState}
          onSelectRun={(rid) => navigateTab("runs", { runId: rid, nodeId: null })}
          onSelectNode={(nid) => navigateTab("runs", { nodeId: nid })}
        />
      ) : (
      <div ref={workspace} className="relative flex min-h-0 flex-1 overflow-hidden">
        {showCanvas && !floatingChatOpen && (
          <button
            type="button"
            data-testid="workflow-floating-chat-toggle"
            data-wf-canvas-overlay="true"
            aria-label="展开 AI 助手"
            title="展开 AI 助手"
            onClick={() => setFloatingChatOpen(true)}
            style={{ top: `${12 + topBannerHeight}px` }}
            className="absolute left-3 z-20 inline-flex size-10 cursor-pointer items-center justify-center rounded-xl border border-border/70 bg-background/95 text-foreground shadow-sm transition-[top,background-color] duration-150 ease-out hover:bg-muted"
          >
            <Bot className="size-4" />
            {(isRunning || needsUserAttention) && (
              <span
                className={`absolute top-1.5 right-1.5 size-2 rounded-full ${
                  needsUserAttention ? "bg-amber-500" : "animate-pulse bg-indigo-500"
                }`}
              />
            )}
          </button>
        )}

        <div
          data-testid="workflow-chat-panel"
          data-layout={showCanvas ? "floating" : "full"}
          data-collapsed={showCanvas && !floatingChatOpen ? "true" : "false"}
          data-wf-canvas-overlay={showCanvas ? "true" : undefined}
          aria-hidden={showCanvas && !floatingChatOpen ? true : undefined}
          className={
            showCanvas
              ? `absolute bottom-3 left-3 z-20 flex min-h-0 flex-col overflow-hidden rounded-2xl border border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] shadow-[0_8px_28px_-12px_rgba(0,0,0,0.22)] transition-[opacity,transform,visibility,top] duration-200 ease-out dark:shadow-[0_12px_32px_-12px_rgba(0,0,0,0.55)] ${
                  floatingChatOpen
                    ? "translate-x-0 opacity-100 backdrop-blur-md backdrop-saturate-150"
                    : "pointer-events-none -translate-x-2 opacity-0"
                }`
              : "flex min-h-0 min-w-0 flex-1 flex-col"
          }
          style={
            showCanvas
              ? {
                  width: floatingPanelWidth,
                  top: `${12 + topBannerHeight}px`,
                  visibility: floatingChatOpen ? "visible" : "hidden",
                }
              : undefined
          }
        >
          {showCanvas && (
            <div
              data-testid="workflow-floating-chat-header"
              className="flex shrink-0 items-center justify-between px-3 pt-2.5 pb-1"
            >
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <span className="relative inline-flex size-6 items-center justify-center rounded-lg bg-foreground/[0.05] text-foreground/80">
                  <Bot className="size-3.5" />
                  {isRunning && (
                    <span className="absolute -top-0.5 -right-0.5 size-1.5 animate-pulse rounded-full bg-indigo-500" />
                  )}
                </span>
              </div>
              <button
                type="button"
                data-testid="workflow-floating-chat-collapse"
                aria-label="折叠 AI 助手"
                title="折叠 AI 助手"
                onClick={() => setFloatingChatOpen(false)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
              >
                <PanelLeftClose className="size-4" />
              </button>
            </div>
          )}

          <div
            data-testid="workflow-scroll-fade-mask"
            className="min-h-0 flex-1 overflow-hidden"
            style={{
              WebkitMaskImage:
                "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.14) 5px, rgba(0, 0, 0, 0.68) 14px, #000 24px)",
              maskImage:
                "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.14) 5px, rgba(0, 0, 0, 0.68) 14px, #000 24px)",
            }}
          >
            <div
              ref={scrollRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                setIsAwayFromBottom(el.scrollHeight - el.scrollTop - el.clientHeight >= 72);
              }}
              className="size-full overflow-y-auto px-3 pt-3 pb-4"
            >
              <div className="mx-auto flex min-h-full w-full max-w-2xl flex-col gap-3.5">
                {branchId && !messagesLoading && !isAiReadOnly && messages.length === 0 && !activeRunId && (
                  <div
                    data-testid="workflow-empty-guide"
                    className="flex flex-1 flex-col items-center justify-center px-2 py-6 text-center"
                  >
                    <div className="mb-2.5 flex size-9 items-center justify-center rounded-2xl border border-border/70 bg-muted/40 text-indigo-500">
                      <Sparkles className="size-4" />
                    </div>
                    <h2 className="text-sm font-medium text-foreground">
                      通过自然语言完善此工作流
                    </h2>
                    <p className="mt-1.5 max-w-[260px] text-xs leading-relaxed text-muted-foreground">
                      描述节点或条件分支，实时同步到画布。
                    </p>
                    <div className="mt-4 flex max-w-[300px] flex-wrap items-center justify-center gap-2">
                      {SUGGESTIONS.map((s) => (
                        <button
                          key={s.label}
                          type="button"
                          disabled={draftPending || !branchId || sending || isAiReadOnly}
                          onClick={() => void handleSendInstruction(s.prompt)}
                          className={`cursor-pointer rounded-full border border-border/80 px-3.5 py-1.5 text-xs text-foreground/85 transition-colors disabled:opacity-40 ${
                            showCanvas
                              ? "bg-background hover:bg-muted"
                              : "bg-background/90 hover:bg-muted"
                          }`}
                        >
                          {s.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {!messagesLoading && isAiReadOnly && messages.length === 0 && !activeRunId && (
                  <div
                    data-testid="workflow-ai-readonly-empty"
                    className="flex flex-1 flex-col items-center justify-center px-4 py-6 text-center"
                  >
                    <div className="mb-2.5 flex size-9 items-center justify-center rounded-2xl border border-border/70 bg-muted/40 text-muted-foreground">
                      <Lock className="size-4" />
                    </div>
                    <h2 className="text-sm font-medium text-foreground">
                      {isVersionReadOnly
                        ? `v${viewingVersion!.version_num} 只读快照`
                        : workflow.archived
                          ? "工作流已归档"
                          : "只读工作流"}
                    </h2>
                    <p className="mt-1.5 max-w-[240px] text-xs leading-relaxed text-muted-foreground">
                      {isVersionReadOnly
                        ? "已发布版本快照不可修改，切回草稿后可使用 AI 助手调整。"
                        : workflow.archived
                          ? "恢复工作流后可使用 AI 助手继续调整。"
                          : "当前账号仅有查看权限，AI 助手不可修改此工作流。"}
                    </p>
                  </div>
                )}

                {messages.map((msg) => {
                  if (msg.role === "user") {
                    const stripped = msg.content.replace(
                      /^请针对当前工作流（workflow_id=[^）]+）完成以下调整，直接更新该工作流草稿(?:并简洁说明改动|，仅用一句话概括改动，不列出工作流 ID 或操作按钮)：\n/,
                      "",
                    );
                    const { refs: msgNodeRefs, body: strippedBody } = parseWorkflowNodeRefs(stripped);
                    const intent = parseWorkflowPromptIntent(strippedBody);
                    return (
                      <div key={msg.node_id} className="flex justify-end">
                        {intent ? (
                          <WorkflowPromptBlock body={intent.body} />
                        ) : (
                          <div className="max-w-[85%] space-y-2 rounded-2xl bg-white px-4 py-2.5 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100">
                            {msgNodeRefs.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                {msgNodeRefs.map((refNode) => (
                                  <WorkflowNodeRefChip key={refNode.id} node={refNode} compact />
                                ))}
                              </div>
                            )}
                            {strippedBody && (
                              <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{strippedBody}</div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  }
                  return (
                    <div key={msg.node_id} className="space-y-2.5">
                      {msg.run_id && (
                        <RunTrace
                          session={session}
                          runId={msg.run_id}
                          durationMs={msg.duration_ms}
                          onSelectSource={onSelectCitation}
                        />
                      )}
                      <AssistantMessageContent
                        session={session}
                        runId={msg.run_id}
                        content={msg.content}
                        onSelectCitation={onSelectCitation}
                      />
                    </div>
                  );
                })}

                {activeRunId && !messages.some((m) => m.role === "assistant" && m.run_id === activeRunId) && (
                  <div className="space-y-2.5">
                    {isRunning &&
                      (liveTrace.length === 0 ? (
                        <AiStatus
                          state="thinking"
                          label={activitySummary || "正在更新工作流…"}
                          className="h-6 text-xs"
                        />
                      ) : (
                        <RunTrace
                          session={session}
                          runId={activeRunId}
                          liveItems={liveTrace}
                          active={isRunning}
                          onSelectSource={onSelectCitation}
                        />
                      ))}
                    {activeRunStatus === "WAITING_INPUT" && (
                      <InteractionHost
                        key={activeRunId}
                        interaction={pendingInteraction}
                        busy={interactionBusy}
                        error={interactionError}
                        onHumanInput={(values, secrets) => void handleHumanInputSubmit(values, secrets)}
                      />
                    )}
                    {streamingText && <StreamingResponse text={streamingText} status="streaming" actions={false} />}
                  </div>
                )}

                {interactionReceipt && <InteractionReceipt text={interactionReceipt} />}

                {sendError && (
                  <div
                    role="alert"
                    className="rounded-xl border border-rose-500/25 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-700 dark:text-rose-300"
                  >
                    {sendError}
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Unified Global PromptBox Composer */}
          <div className="shrink-0 px-2.5 pb-2.5 pt-1">
            <div className="relative mx-auto w-full max-w-2xl">
              <ScrollToBottomButton
                visible={isAwayFromBottom}
                onClick={() => {
                  const el = scrollRef.current;
                  if (!el) return;
                  setIsAwayFromBottom(false);
                  if (typeof el.scrollTo === "function") {
                    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
                  } else {
                    el.scrollTop = el.scrollHeight;
                  }
                }}
              />
              <AttachmentTray
                attachments={wfAttachments}
                onRemove={(localId) => setWfAttachments((prev) => prev.filter((a) => a.localId !== localId))}
                onRetry={(att) => {
                  if (att.rawFile) void uploadSingleFile(att.rawFile, att.localId);
                }}
              />
              {workflow.archived ? (
                <div
                  data-testid="workflow-ai-readonly-notice"
                  className="rounded-full border border-border bg-background/70 px-4 py-2.5 text-center text-xs text-muted-foreground"
                >
                  此工作流已归档，恢复后可继续修改或运行
                </div>
              ) : isVersionReadOnly ? (
                <div
                  data-testid="workflow-ai-readonly-notice"
                  className="rounded-full border border-indigo-500/25 bg-indigo-500/[0.06] px-4 py-2.5 text-center text-xs text-indigo-700 dark:text-indigo-300"
                >
                  当前为 v{viewingVersion!.version_num} 只读快照，AI 不可修改，切回草稿后可继续调整
                </div>
              ) : isPermissionReadOnly ? (
                <div
                  data-testid="workflow-ai-readonly-notice"
                  className="rounded-full border border-border bg-background/70 px-4 py-2.5 text-center text-xs text-muted-foreground"
                >
                  当前工作流为只读权限，AI 不可修改
                </div>
              ) : (
                <PromptBox
                  className={showCanvas ? "bg-white/70 dark:bg-[#2a2a2d]/65" : undefined}
                  inputRef={promptInputRef}
                  allowEmpty={wfAttachments.some((a) => a.status === "ready") || referencedNodes.length > 0}
                  disabled={
                    draftPending ||
                    !branchId ||
                    sending ||
                    !!pendingInteraction ||
                    wfAttachments.some((a) => a.status !== "ready")
                  }
                  value={promptInput}
                  onValueChange={setPromptInput}
                  status={isRunning ? "streaming" : "idle"}
                  onStop={() => {
                    if (activeRunId) void sendRunCommand(session, activeRunId, "cancel");
                  }}
                  placeholder="描述你想调整的工作流…"
                  hint="长按选择思考深度"
                  headerSlot={
                    referencedNodes.length > 0 ? (
                      <div data-testid="composer-node-refs" className="flex flex-wrap items-center gap-1.5">
                        {referencedNodes.map((refNode) => (
                          <WorkflowNodeRefChip
                            key={refNode.id}
                            node={refNode}
                            onRemove={() =>
                              setReferencedNodes((prev) => prev.filter((n) => n.id !== refNode.id))
                            }
                          />
                        ))}
                      </div>
                    ) : undefined
                  }
                  actions={
                    <div className="flex w-full min-w-0 items-center gap-1">
                      <ModelPicker models={pickerModels} value={selectedModelId} onChange={setSelectedModelId} />
                    </div>
                  }
                  voiceAction={
                    <VoiceRecorderButton disabled={!branchId} onRecorded={(file) => void uploadSingleFile(file)} />
                  }
                  plusAction={
                    <AttachmentMenuButton
                      onSelectLocalFiles={handleFilesSelected}
                      onOpenLibrary={() => void handleOpenLibraryPicker()}
                      globalMemoryEnabled={false}
                      onToggleGlobalMemory={() => {}}
                      disabled={!branchId}
                    />
                  }
                  onSubmit={async (text, effort) => {
                    await handleSendInstruction(text, effort);
                  }}
                />
              )}
            </div>
          </div>
        </div>

        <div className={showCanvas ? "flex min-w-0 flex-1 flex-col overflow-hidden" : "hidden"}>
          <WorkflowCanvasDrawer
            session={session}
            workflowId={workflowId}
            workspaceTab="design"
            initialOpenDebug={pendingCanvasPanel === "debug"}
            initialOpenVariables={pendingCanvasPanel === "state"}
            initialOpenEnv={pendingCanvasPanel === "env"}
            onConsumeInitialPanel={() => setPendingCanvasPanel(null)}
            designSession={designSession}
            onDesignSessionChange={setDesignSession}
            onOpenApiModal={(ver) => openApiOverlay(ver?.version_id ?? null)}
            onOpenSettings={openSettingsOverlay}
            onToggleArchive={() => void handleToggleArchive()}
            archiveBusy={archiveBusy}
            deleteAction={deleteAction}
            onOpenWorkspaceTab={(tab, opts) => navigateTab(tab, opts)}
            initialRunId={null}
            initialNodeId={selectedNodeIdState}
            initialVersionId={initialVersionId}
            embedded
            focusMode={false}
            statusHost={statusHost}
            actionHost={actionHost}
            leftOverlayInset={leftOverlayInset}
            topLeftInset={topLeftInset}
            onTopBannerHeightChange={setTopBannerHeight}
            onPendingChange={setDraftPending}
            agentBusy={sending || isRunning || !!pendingInteraction}
            onWorkflowChanged={refreshWorkflowSurface}
            onReferenceNode={handleReferenceNode}
            onViewingVersionChange={setViewingVersion}
          />
        </div>
      </div>
      )}

      {/* Streamlined API Access Modal */}
      {apiModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="API 接入"
          data-testid="workflow-api-modal"
          onClick={() => setApiModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-2xl"
          >
            <div className="flex shrink-0 items-center justify-between border-b border-border/60 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Code2 className="size-4 text-muted-foreground" />
                <h2 className="text-[15px] font-semibold text-foreground">API 接入</h2>
              </div>
              <button
                type="button"
                aria-label="关闭 API 接入面板"
                data-testid="workflow-api-modal-close"
                onClick={() => setApiModalOpen(false)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="size-4" />
              </button>
            </div>
            <WorkflowApiTabView
              session={session}
              workflow={workflow}
              initialVersionId={selectedApiVersionId}
              onPublishRequested={() => {
                setApiModalOpen(false);
                navigateTab("design");
              }}
            />
          </div>
        </div>
      )}

      {/* Streamlined Workflow Settings Modal */}
      {settingsModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="流程设置"
          data-testid="workflow-settings-modal"
          onClick={() => setSettingsModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-2xl"
          >
            <div className="flex shrink-0 items-center justify-between border-b border-border/60 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Settings2 className="size-4 text-muted-foreground" />
                <h2 className="text-[15px] font-semibold text-foreground">流程设置</h2>
              </div>
              <button
                type="button"
                aria-label="关闭流程设置面板"
                data-testid="workflow-settings-modal-close"
                onClick={() => setSettingsModalOpen(false)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="size-4" />
              </button>
            </div>
            <WorkflowSettingsTabView
              session={session}
              workflow={workflow}
              activeDsl={designSession?.dsl ?? workflow.draft_dsl}
              onWorkflowChanged={refreshWorkflowSurface}
            />
          </div>
        </div>
      )}
    </section>
  );
}
