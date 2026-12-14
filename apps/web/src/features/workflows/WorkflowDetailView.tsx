"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Archive,
  ArchiveRestore,
  ArrowLeft,
  Bot,
  Maximize2,
  Minimize2,
  Loader2,
  PanelLeftClose,
  PanelRightClose,
  PanelRightOpen,
  Pin,
  PinOff,
  ShieldAlert,
  Sparkles,
  Workflow,
} from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import { AttachmentMenuButton, AttachmentTray } from "@/components/chat/AttachmentTray";
import { RunTrace } from "@/components/chat/RunTrace";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import type { CitationRef } from "@/components/citation/types";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import type { ApprovalDecision } from "@/components/interaction/ApprovalInteraction";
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
  applyPresentationEventToTrace,
  fetchBranchRuns,
  fetchMessages,
  sendRunCommand,
  startRun,
  streamRunPresentationEvents,
  submitApprovalDecisions,
  submitHumanInput,
  uploadLibraryFile,
  workflowsApi,
} from "@/lib/api";
import { type ComposerAttachment, emptyRun, useWorkspaceStore } from "@/lib/store";
import { WorkflowCanvasDrawer } from "./WorkflowCanvasDrawer";
import { WorkflowPromptBlock, parseWorkflowPromptIntent } from "./WorkflowPromptBlock";

function isForbiddenError(err: unknown): boolean {
  if (!err) return false;
  const msg = err instanceof Error ? err.message : String(err);
  return /\b403\b|forbidden|permission|权限/i.test(msg);
}

const SUGGESTIONS = [
  { label: "拆为多步骤并加人工确认", prompt: "帮我拆解成多步骤并在发布前加入人工确认节点" },
  { label: "按结果添加条件分支", prompt: "增加条件分支，根据分析结果走不同输出路径" },
  { label: "每周五 17:00 定时运行", prompt: "配置为每周五 17:00 自动定时执行" },
] as const;

export function WorkflowDetailView({
  session,
  workflowId,
  pickerModels = [{ id: "default", name: "默认模型", provider: "Deep Agent" }],
  initialRunId = null,
  initialPrompt = null,
  onConsumeInitialPrompt,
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
  initialRunId?: string | null;
  initialPrompt?: string | null;
  onConsumeInitialPrompt?: () => void;
  isPinned: boolean;
  onTogglePin: () => void;
  onBackToList: () => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
  onFocusChange?: (focus: boolean) => void;
  onWorkflowChanged?: () => void;
}) {
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const { selectedModelId, setSelectedModelId, permissionMode, setPermissionMode, runs, beginRun, patchRun } =
    useWorkspaceStore();

  const [mode, setMode] = useState<"split" | "chat" | "canvas">("split");
  const [floatingChatOpen, setFloatingChatOpen] = useState(true);
  const [statusHost, setStatusHost] = useState<HTMLDivElement | null>(null);
  const [actionHost, setActionHost] = useState<HTMLDivElement | null>(null);
  const [draftPending, setDraftPending] = useState(false);
  const workspace = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const ratioKey = `workflow-chat-ratio:${session.tenantId}:${session.principalId}`;
  const [ratio, setRatio] = useState(35);
  useEffect(() => {
    try {
      const value = Number(localStorage.getItem(ratioKey));
      if (value > 0 && value < 100) setRatio(value);
    } catch {
      /* storage unavailable */
    }
  }, [ratioKey]);
  useEffect(() => {
    const el = workspace.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, [actionHost]);
  useEffect(() => {
    onFocusChange?.(mode === "canvas");
    return () => onFocusChange?.(false);
  }, [mode, onFocusChange]);
  const narrow = width > 0 && width < 700;
  const isFocusMode = mode === "canvas";
  const split = mode === "split" && !narrow;
  const showCanvas = split || isFocusMode;
  const chatWidth = Math.max(320, Math.min(width - 365, (width * ratio) / 100));
  const floatingPanelWidth = width > 0 ? Math.min(400, Math.max(280, Math.min(360, width - 24))) : 360;
  const leftOverlayInset = isFocusMode
    ? floatingChatOpen
      ? floatingPanelWidth + 24
      : 0
    : split
      ? chatWidth
      : 0;
  const topLeftInset = isFocusMode
    ? floatingChatOpen
      ? floatingPanelWidth + 24
      : 64
    : split
      ? chatWidth + 12
      : 0;
  const resize = (pixels: number, persist: boolean) => {
    const value = (Math.max(320, Math.min(width - 365, pixels)) * 100) / width;
    setRatio(value);
    if (persist) {
      try {
        localStorage.setItem(ratioKey, String(value));
      } catch {
        /* session only */
      }
    }
  };
  const [promptInput, setPromptInput] = useState("");
  const [wfAttachments, setWfAttachments] = useState<ComposerAttachment[]>([]);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [interactionBusy, setInteractionBusy] = useState(false);
  const [interactionError, setInteractionError] = useState<string | null>(null);
  const [interactionReceipt, setInteractionReceipt] = useState<string | null>(null);
  const [archiving, setArchiving] = useState(false);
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
    queryKey: ["workflow", session.tenantId, workflowId],
    queryFn: () => workflowsApi(session).get(workflowId),
    retry: false,
  });

  // Ensure a dedicated, group-isolated conversation for this workflow workspace
  useEffect(() => {
    if (!workflow) return;
    let cancelled = false;
    setThreadBinding(null);
    workflowsApi(session)
      .ensureConversation(workflowId)
      .then((res) => {
        if (!cancelled) {
          setThreadBinding({ conversationId: res.conversation_id, branchId: res.branch_id });
        }
      })
      .catch(() => {
        // Read-only viewers without write permission can still inspect canvas & runs.
      });
    return () => {
      cancelled = true;
    };
  }, [session, workflowId, workflow?.workflow_id]);

  const branchId = threadBinding?.branchId ?? null;
  const conversationId = threadBinding?.conversationId ?? null;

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
    activeRunStatus === "WAITING_APPROVAL" ||
    activeRunStatus === "WAITING_INPUT" ||
    Boolean(pendingInteraction);

  // Auto-expand the collapsed floating AI panel whenever Agent requests approval or human input
  useEffect(() => {
    if (isFocusMode && needsUserAttention && !floatingChatOpen) {
      setFloatingChatOpen(true);
    }
  }, [isFocusMode, needsUserAttention, floatingChatOpen]);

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
    (runId: string, targetBranchId: string, targetConvId: string) => {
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
        } else if (evt.event_type === "ApprovalRequired") {
          setInteractionReceipt(null);
          setInteractionError(null);
          patchRun(targetBranchId, runId, () => ({
            activeRunStatus: "WAITING_APPROVAL",
            pendingInteraction: {
              kind: "approval",
              pending_tool_calls:
                (evt.payload.pending_tool_calls as Array<{
                  tool_call_id: string;
                  name: string;
                  description: string;
                }>) ?? [],
            },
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
            subscribeToRun(latest.run_id, branchId, conversationId);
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

  const handleSendInstruction = useCallback(
    async (rawText: string, effort?: PromptEffort) => {
      const clean = rawText.trim();
      const readyIds = wfAttachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if ((!clean && readyIds.length === 0) || !branchId || !conversationId || sending) return;
      setSending(true);
      setSendError(null);
      const contextualPrompt = `请针对当前工作流（workflow_id=${workflowId}，名称「${workflow?.name ?? ""}」）完成以下调整，直接更新该工作流草稿，仅用一句话概括改动，不列出工作流 ID 或操作按钮：\n${clean || "请结合附件内容完善当前工作流。"}`;
      try {
        const run = await startRun(session, branchId, {
          prompt: contextualPrompt,
          attachment_ids: readyIds,
          model_id: selectedModelId,
          permission_mode: permissionMode,
          reasoning_effort: effort?.id,
        });
        setWfAttachments([]);
        void queryClient.invalidateQueries({ queryKey: ["messages", branchId] });
        beginRun(branchId, run.run_id);
        subscribeToRun(run.run_id, branchId, conversationId);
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
      permissionMode,
      queryClient,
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
    if (!initialPrompt || !branchId || !conversationId) return;
    const key = `${workflowId}:${initialPrompt}`;
    if (initialPromptSentRef.current === key) return;
    initialPromptSentRef.current = key;
    onConsumeInitialPrompt?.();
    void handleSendInstruction(initialPrompt);
  }, [initialPrompt, branchId, conversationId, workflowId, onConsumeInitialPrompt, handleSendInstruction]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
      setIsAwayFromBottom(false);
    }
  }, [messages.length, streamingText]);

  const handleApprovalSubmit = async (decisions: ApprovalDecision[]) => {
    if (!activeRunId || !branchId || !conversationId || interactionBusy) return;
    setInteractionBusy(true);
    setInteractionError(null);
    try {
      await submitApprovalDecisions(session, activeRunId, decisions);
      patchRun(branchId, activeRunId, () => ({ activeRunStatus: "RUNNING", pendingInteraction: null }));
      setInteractionReceipt("已提交审批决定");
      subscribeToRun(activeRunId, branchId, conversationId);
    } catch {
      setInteractionError("提交失败，请重试");
    } finally {
      setInteractionBusy(false);
    }
  };

  const handleHumanInputSubmit = async (values: Record<string, unknown>, secrets: Record<string, string>) => {
    if (!activeRunId || !branchId || !conversationId || interactionBusy) return;
    setInteractionBusy(true);
    setInteractionError(null);
    try {
      await submitHumanInput(session, activeRunId, values, secrets);
      patchRun(branchId, activeRunId, () => ({ activeRunStatus: "RUNNING", pendingInteraction: null }));
      setInteractionReceipt("已提交补充信息");
      subscribeToRun(activeRunId, branchId, conversationId);
    } catch {
      setInteractionError("提交失败，请重试");
    } finally {
      setInteractionBusy(false);
    }
  };

  const handleToggleArchive = async () => {
    if (!workflow || archiving) return;
    setArchiving(true);
    try {
      await workflowsApi(session).archive(workflow.workflow_id, !workflow.archived);
      refreshWorkflowSurface();
    } finally {
      setArchiving(false);
    }
  };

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

  const defStatusLabel = workflow.archived
    ? "已归档"
    : workflow.published_version_id
      ? `已发布 v${workflow.latest_version_num}`
      : "草稿";

  return (
    <section data-testid="workflow-detail-view" className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Compact Top Breadcrumb & Separated Status Header */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border/50 px-2 pt-0 pb-2 sm:px-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="workflow-back-to-list"
            disabled={draftPending}
            onClick={onBackToList}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
          >
            <ArrowLeft className="size-3.5" />
            <span>工作流</span>
          </button>
          <span className="text-muted-foreground/40">/</span>
          <div className="flex min-w-0 items-center gap-2">
            <Workflow className="size-4 shrink-0 text-indigo-500/80 dark:text-indigo-400" />
            <h1 className="truncate text-sm font-semibold text-foreground">{workflow.name}</h1>
          </div>
          <div className="hidden items-center gap-2 pl-0.5 text-[11px] text-muted-foreground md:flex">
            <span className="rounded-full bg-foreground/[0.06] px-2 py-0.5">{defStatusLabel}</span>
          </div>
          <div
            ref={setStatusHost}
            data-testid="workflow-title-status"
            className="flex shrink-0 flex-wrap items-center gap-1.5 text-xs"
          />
        </div>

        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div ref={setActionHost} className="flex min-w-0 flex-wrap items-center gap-2 text-xs" />
          <div className="flex items-center gap-1">
            {!workflow.archived && (
              <button
                type="button"
                title={isPinned ? "取消置顶" : "置顶到侧边栏"}
                aria-label={isPinned ? "取消置顶工作流" : "置顶工作流"}
                onClick={onTogglePin}
                className="inline-flex size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground"
              >
                {isPinned ? <PinOff className="size-4" /> : <Pin className="size-4" />}
              </button>
            )}
            <button
              type="button"
              title={workflow.archived ? "恢复工作流" : "归档工作流"}
              aria-label={workflow.archived ? "恢复工作流" : "归档工作流"}
              disabled={archiving || draftPending || isRunning}
              onClick={() => void handleToggleArchive()}
              className="inline-flex size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground disabled:opacity-40"
            >
              {workflow.archived ? <ArchiveRestore className="size-4" /> : <Archive className="size-4" />}
            </button>
            {!narrow && (
              <button
                type="button"
                className="rounded-lg p-2 hover:bg-muted"
                aria-label={mode === "canvas" ? "退出专注" : "专注画布"}
                title={mode === "canvas" ? "退出专注" : "专注画布"}
                onClick={() => setMode(mode === "canvas" ? "split" : "canvas")}
              >
                {mode === "canvas" ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
              </button>
            )}
            <button
              type="button"
              onClick={() => setMode(showCanvas ? "chat" : narrow ? "canvas" : "split")}
              className="inline-flex items-center gap-1.5 rounded-lg p-2 text-xs hover:bg-muted"
            >
              {showCanvas ? <PanelRightClose className="size-4" /> : <PanelRightOpen className="size-4" />}
              {showCanvas ? "收起画布" : "展开画布"}
            </button>
          </div>
        </div>
      </header>
      <div ref={workspace} className="relative flex min-h-0 flex-1 overflow-hidden">
        {isFocusMode && !floatingChatOpen && (
          <button
            type="button"
            data-testid="workflow-floating-chat-toggle"
            data-wf-canvas-overlay="true"
            aria-label="展开 AI 助手"
            title="展开 AI 助手"
            onClick={() => setFloatingChatOpen(true)}
            className="absolute top-3 left-3 z-20 inline-flex size-10 cursor-pointer items-center justify-center rounded-xl border border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] text-foreground shadow-[0_6px_20px_-8px_rgba(0,0,0,0.22)] backdrop-blur-md backdrop-saturate-150 transition-colors hover:bg-muted/80 dark:shadow-[0_8px_24px_-10px_rgba(0,0,0,0.6)]"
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
          data-layout={isFocusMode ? "floating" : split ? "split" : "full"}
          data-collapsed={isFocusMode && !floatingChatOpen ? "true" : "false"}
          data-wf-canvas-overlay={showCanvas ? "true" : undefined}
          aria-hidden={isFocusMode && !floatingChatOpen ? true : undefined}
          className={
            isFocusMode
              ? `absolute top-3 bottom-3 left-3 z-20 flex min-h-0 flex-col overflow-hidden rounded-2xl border border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] shadow-[0_8px_28px_-12px_rgba(0,0,0,0.22)] backdrop-blur-md backdrop-saturate-150 transition-[opacity,transform,visibility] duration-200 ease-out dark:shadow-[0_12px_32px_-12px_rgba(0,0,0,0.55)] ${
                  floatingChatOpen
                    ? "translate-x-0 opacity-100"
                    : "pointer-events-none -translate-x-2 opacity-0"
                }`
              : split
                ? "absolute inset-y-0 left-0 z-20 flex min-h-0 flex-col overflow-hidden rounded-l-xl border-r border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] backdrop-blur-md backdrop-saturate-150"
                : "flex min-h-0 min-w-0 flex-col"
          }
          style={
            isFocusMode
              ? {
                  width: floatingPanelWidth,
                  visibility: floatingChatOpen ? "visible" : "hidden",
                }
              : { width: split ? chatWidth : "100%" }
          }
        >
          {isFocusMode && (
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
              className={`size-full overflow-y-auto ${isFocusMode ? "px-3 pt-3 pb-4" : "px-4 pt-8 pb-8"}`}
            >
              <div className={`mx-auto flex min-h-full w-full max-w-2xl flex-col ${isFocusMode ? "gap-3.5" : "gap-5"}`}>
                {branchId && !messagesLoading && !workflow.archived && messages.length === 0 && !activeRunId && (
                  <div
                    data-testid="workflow-empty-guide"
                    className={`flex flex-1 flex-col items-center justify-center text-center ${
                      isFocusMode ? "px-2 py-6" : "py-8"
                    }`}
                  >
                    <div
                      className={`mb-2.5 flex items-center justify-center rounded-2xl border border-border/70 bg-muted/40 text-indigo-500 ${
                        isFocusMode ? "size-9" : "size-10"
                      }`}
                    >
                      <Sparkles className={isFocusMode ? "size-4" : "size-5"} />
                    </div>
                    <h2 className={isFocusMode ? "text-sm font-medium text-foreground" : "text-[15px] font-medium text-foreground"}>
                      通过自然语言完善此工作流
                    </h2>
                    <p
                      className={`mt-1.5 text-xs leading-relaxed text-muted-foreground ${
                        isFocusMode ? "max-w-[260px]" : "max-w-sm"
                      }`}
                    >
                      {isFocusMode
                        ? "描述步骤、条件分支或定时规则，实时同步到画布。"
                        : "直接描述你想增删的步骤、条件分支或定时规则，AI 会同步更新右侧画布草稿。"}
                    </p>
                    <div
                      className={`mt-4 flex flex-wrap items-center justify-center gap-2 ${
                        isFocusMode ? "max-w-[300px]" : "max-w-md"
                      }`}
                    >
                      {SUGGESTIONS.map((s) => (
                        <button
                          key={s.label}
                          type="button"
                          disabled={draftPending || !branchId || sending || workflow.archived}
                          onClick={() => void handleSendInstruction(s.prompt)}
                          className={`cursor-pointer rounded-full border border-border/80 px-3.5 py-1.5 text-xs text-foreground/85 transition-colors disabled:opacity-40 ${
                            showCanvas
                              ? "bg-background/50 backdrop-blur-sm hover:bg-background/75"
                              : "bg-background/90 hover:bg-muted"
                          }`}
                        >
                          {s.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {messages.map((msg) => {
                  if (msg.role === "user") {
                    const stripped = msg.content.replace(
                      /^请针对当前工作流（workflow_id=[^）]+）完成以下调整，直接更新该工作流草稿(?:并简洁说明改动|，仅用一句话概括改动，不列出工作流 ID 或操作按钮)：\n/,
                      "",
                    );
                    const intent = parseWorkflowPromptIntent(stripped);
                    return (
                      <div key={msg.node_id} className="flex justify-end">
                        {intent ? (
                          <WorkflowPromptBlock body={intent.body} />
                        ) : (
                          <div className="max-w-[85%] rounded-2xl bg-white px-4 py-2.5 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100">
                            <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{stripped}</div>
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
                    {(activeRunStatus === "WAITING_APPROVAL" || activeRunStatus === "WAITING_INPUT") && (
                      <InteractionHost
                        key={activeRunId}
                        interaction={pendingInteraction}
                        busy={interactionBusy}
                        error={interactionError}
                        onApproval={(decisions) => void handleApprovalSubmit(decisions)}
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
          <div className={isFocusMode ? "shrink-0 px-2.5 pb-2.5 pt-1" : "shrink-0 px-2 pb-2 pt-1"}>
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
                <div className="rounded-full border border-border bg-background/70 px-4 py-2.5 text-center text-xs text-muted-foreground">
                  此工作流已归档，恢复后可继续修改或运行
                </div>
              ) : (
                <PromptBox
                  className={showCanvas ? "bg-white/60 backdrop-blur-md dark:bg-[#2a2a2d]/55" : undefined}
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
                  placeholder={
                    isFocusMode ? "描述你想调整的工作流…" : "用自然语言描述你想如何调整此工作流的步骤、分支或定时…"
                  }
                  hint="长按选择思考深度"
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
                      permissionMode={permissionMode}
                      onTogglePermissionMode={setPermissionMode}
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

        {split && (
          <div
            role="separator"
            aria-label="调整对话宽度"
            aria-orientation="vertical"
            tabIndex={0}
            aria-valuenow={Math.round(chatWidth)}
            aria-valuemin={320}
            aria-valuemax={Math.max(320, width - 365)}
            data-wf-canvas-overlay="true"
            style={{ left: chatWidth }}
            className="absolute inset-y-0 z-20 w-2 -translate-x-1 touch-none cursor-col-resize"
            onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
            onPointerMove={(e) => {
              if (e.currentTarget.hasPointerCapture(e.pointerId))
                resize(e.clientX - workspace.current!.getBoundingClientRect().left, false);
            }}
            onPointerUp={(e) => resize(e.clientX - workspace.current!.getBoundingClientRect().left, true)}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                e.preventDefault();
                resize(chatWidth + (e.key === "ArrowLeft" ? -20 : 20), true);
              }
            }}
          />
        )}
        <div className={showCanvas ? "flex min-w-0 flex-1 flex-col overflow-hidden" : "hidden"}>
          <WorkflowCanvasDrawer
            session={session}
            workflowId={workflowId}
            initialRunId={initialRunId}
            embedded
            focusMode={isFocusMode}
            statusHost={statusHost}
            actionHost={actionHost}
            leftOverlayInset={leftOverlayInset}
            topLeftInset={topLeftInset}
            onPendingChange={setDraftPending}
            agentBusy={sending || isRunning || !!pendingInteraction}
            onWorkflowChanged={refreshWorkflowSurface}
          />
        </div>
      </div>
    </section>
  );
}
