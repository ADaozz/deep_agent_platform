"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FileText,
  FolderOpen,
  Info,
  MessageSquarePlus,
  Pause,
  Play,
  Search,
  Trash2,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Streamdown } from "streamdown";

import { ArtifactInspector } from "@/components/chat/ArtifactInspector";
import { AttachmentMenuButton, AttachmentTray } from "@/components/chat/AttachmentTray";
import { CommandPalette } from "@/components/chat/CommandPalette";
import { RunTrace } from "@/components/chat/RunTrace";
import { VoiceAttachment } from "@/components/chat/VoiceAttachment";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import { type ApprovalDecision } from "@/components/interaction/ApprovalInteraction";
import { useModalHost } from "@/components/modal/ModalHost";
import { AboutModal, LibraryPickerModal } from "@/components/modal/Modals";
import { AiStatus, type AiStatusState } from "@/components/ui/ai-status";
import { Attachment, AttachmentContent, AttachmentDescription, AttachmentMedia, AttachmentTitle } from "@/components/ui/attachment";
import FluidOrb from "@/components/ui/fluid-orb";
import { Kbd, KbdGroup } from "@/components/ui/kbd";
import { WebSearch } from "@/components/ui/web-search";
import { ModelPicker, type PickerModel } from "@/components/ui/model-picker";
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { PromptBox, type PromptEffort } from "@/components/ui/prompt-box";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { Toggle } from "@/components/ui/toggle";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  type ArtifactItem,
  type ConversationItem,
  type HumanInputPrompt,
  type PresentationEventEnvelope,
  bootstrapDevSession,
  createConversation,
  deleteLibraryFile,
  fetchArtifacts,
  fetchBranchRuns,
  fetchConversations,
  fetchLibraryFiles,
  fetchMessages,
  fetchModels,
  sendRunCommand,
  startRun,
  streamRunPresentationEvents,
  submitApprovalDecisions,
  submitHumanInput,
  uploadLibraryFile,
} from "@/lib/api";
import { type ComposerAttachment, useWorkspaceStore } from "@/lib/store";
import { extractWebSources } from "@/lib/citations";
import { useTheme } from "@/lib/theme";

function mapPhaseToAiStatus(phase: string, status: string | null): AiStatusState {
  if (status === "FAILED") return "error";
  if (status === "COMPLETED") return "done";
  if (phase === "searching") return "researching";
  if (phase === "writing") return "writing";
  if (phase === "reading" || phase === "executing" || phase === "subagents") return "analyzing";
  return "thinking";
}

export function WorkspaceApp() {
  const modal = useModalHost();
  const { theme, setTheme } = useTheme();
  const queryClient = useQueryClient();
  const abortRef = useRef<AbortController | null>(null);
  const lastSequencesRef = useRef<Record<string, number>>({});
  const [promptInput, setPromptInput] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [interactionBusy, setInteractionBusy] = useState(false);
  const [interactionError, setInteractionError] = useState<string | null>(null);
  const [interactionReceipt, setInteractionReceipt] = useState<string | null>(null);
  const [liveTrace, setLiveTrace] = useState<Array<{ sequence: number; summary: string; phase: string }>>([]);
  const [commandOpen, setCommandOpen] = useState(false);
  const [isMac, setIsMac] = useState(false);
  const commandReturnFocus = useRef<HTMLElement | null>(null);
  const searchButtonRef = useRef<HTMLButtonElement>(null);
  const lastInteractionRun = useRef<string | null>(null);

  const {
    session,
    activeView,
    activeConversationId,
    activeBranchId,
    selectedModelId,
    permissionMode,
    activeRunId,
    activeRunStatus,
    streamingText,
    activitySummary,
    activityPhase,
    pendingInteraction,
    attachments,
    inspectedArtifact,
    setSession,
    setActiveView,
    setActiveConversation,
    setSelectedModelId,
    setPermissionMode,
    beginRun,
    appendStreamDelta,
    setActivitySummary,
    setRunStatus,
    clearActiveRun,
    addAttachment,
    updateAttachment,
    removeAttachment,
    clearAttachments,
    setInspectedArtifact,
  } = useWorkspaceStore();

  useEffect(() => {
    if (session) return;
    bootstrapDevSession()
      .then((s) => setSession(s))
      .catch(() => {});
  }, [session, setSession]);

  useEffect(() => {
    if (!commandOpen && commandReturnFocus.current) {
      const target = commandReturnFocus.current;
      commandReturnFocus.current = null;
      requestAnimationFrame(() => {
        if (target && target !== document.body) target.focus();
        else searchButtonRef.current?.focus();
      });
    }
  }, [commandOpen]);

  useEffect(() => {
    const platform = `${navigator.platform} ${navigator.userAgent}`;
    setIsMac(/Mac|iPhone|iPad|iPod/i.test(platform));
  }, []);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandOpen((current) => {
          if (!current) {
            commandReturnFocus.current =
              document.activeElement instanceof HTMLElement ? document.activeElement : null;
          }
          return !current;
        });
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, []);

  const { data: models = [] } = useQuery({
    queryKey: ["models", session?.tenantId],
    queryFn: () => fetchModels(session!),
    enabled: !!session,
  });

  useEffect(() => {
    if (!models.length) return;
    if (!models.some((model) => model.model_id === selectedModelId)) {
      setSelectedModelId(models[0].model_id);
    }
  }, [models, selectedModelId, setSelectedModelId]);

  const {
    data: conversations = [],
    isLoading: conversationsLoading,
    isError: conversationsError,
  } = useQuery({
    queryKey: ["conversations", session?.tenantId, session?.workspaceId],
    queryFn: () => fetchConversations(session!),
    enabled: !!session,
  });

  const { data: messages = [] } = useQuery({
    queryKey: ["messages", activeBranchId],
    queryFn: () => fetchMessages(session!, activeBranchId!),
    enabled: !!session && !!activeBranchId,
  });

  const sourcesByMessage = useMemo(
    () =>
      new Map(
        messages.map((message) => [
          message.node_id,
          message.role === "assistant" ? extractWebSources(message.content) : [],
        ]),
      ),
    [messages],
  );

  const { data: artifacts = [] } = useQuery({
    queryKey: ["artifacts", activeConversationId],
    queryFn: () => fetchArtifacts(session!, activeConversationId!),
    enabled: !!session && !!activeConversationId,
  });

  const {
    data: libraryFiles = [],
    refetch: refetchLibrary,
  } = useQuery({
    queryKey: ["library", session?.workspaceId],
    queryFn: () => fetchLibraryFiles(session!),
    enabled: !!session && (activeView === "library" || commandOpen),
  });

  const pickerModels: PickerModel[] = useMemo(
    () =>
      models.length
        ? models.map((m) => ({
            id: m.model_id,
            name: m.label.includes("/") ? m.label.split("/").slice(1).join("/") : m.label,
            // Older API deployments exposed the internal adapter name; never show it as a provider.
            provider: m.provider === "deep-agent-cli" ? undefined : m.provider,
            description: m.description === "Configured default model profile" ? undefined : m.description,
          }))
        : [{ id: "default", name: "Default Model", provider: "Deep Agent" }],
    [models],
  );

  const subscribeToRun = useCallback(
    (runId: string, branchId: string, conversationId: string) => {
      if (!session) return;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      const handleEvent = (evt: PresentationEventEnvelope) => {
        lastSequencesRef.current[runId] = Math.max(lastSequencesRef.current[runId] ?? 0, evt.sequence);
        if (evt.event_type === "MessageDelta") {
          appendStreamDelta(String(evt.payload.text ?? ""));
        } else if (evt.event_type === "ActivitySummaryUpdated") {
          const summary = String(evt.payload.summary ?? "");
          const phase = String(evt.payload.phase ?? "thinking");
          setActivitySummary(summary, phase);
          if (summary) {
            setLiveTrace((current) =>
              current[current.length - 1]?.summary === summary
                ? current
                : [...current, { sequence: evt.sequence, summary, phase }].slice(-50),
            );
          }
        } else if (evt.event_type === "ArtifactAvailable") {
          void queryClient.invalidateQueries({ queryKey: ["artifacts", conversationId] });
        } else if (evt.event_type === "ApprovalRequired") {
          setInteractionReceipt(null);
          setInteractionError(null);
          setRunStatus("WAITING_APPROVAL", {
            kind: "approval",
            pending_tool_calls: (evt.payload.pending_tool_calls as Array<{
              tool_call_id: string;
              name: string;
              description: string;
            }>) ?? [],
          });
        } else if (evt.event_type === "HumanInputRequired") {
          setInteractionReceipt(null);
          setInteractionError(null);
          setRunStatus("WAITING_INPUT", {
            kind: "human_input",
            prompt: (evt.payload.prompt as HumanInputPrompt) ?? {},
          });
        } else if (evt.event_type === "RunStateChanged") {
          setRunStatus(String(evt.payload.status ?? "RUNNING"), undefined);
        } else if (evt.event_type === "RunCompleted") {
          const finalStatus = String(evt.payload.status ?? "COMPLETED");
          setRunStatus(finalStatus, null);
          void queryClient.invalidateQueries({ queryKey: ["messages", branchId] });
          void queryClient.invalidateQueries({ queryKey: ["artifacts", conversationId] });
          void queryClient.invalidateQueries({ queryKey: ["conversations", session.tenantId, session.workspaceId] });
          if (finalStatus === "COMPLETED") {
            clearActiveRun();
          }
        }
      };

      void streamRunPresentationEvents(
        session,
        runId,
        handleEvent,
        ctrl.signal,
        lastSequencesRef.current[runId] ?? 0,
      );
    },
    [session, appendStreamDelta, setActivitySummary, setRunStatus, clearActiveRun, queryClient],
  );

  // Reconnect automatically if returning to a branch with an active or waiting background run
  useEffect(() => {
    if (!session || !activeBranchId || !activeConversationId) return;
    let cancelled = false;
    fetchBranchRuns(session, activeBranchId)
      .then((runs) => {
        if (cancelled) return;
        const latest = runs[0];
        if (!latest) return;
        if (["QUEUED", "PREPARING", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "PAUSED"].includes(latest.status)) {
          setLiveTrace([]);
          beginRun(latest.run_id);
          setRunStatus(latest.status, latest.pending_interaction);
          if (["QUEUED", "PREPARING", "RUNNING"].includes(latest.status)) {
            subscribeToRun(latest.run_id, activeBranchId, activeConversationId);
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [session, activeBranchId, activeConversationId, beginRun, setRunStatus, subscribeToRun]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const uploadSingleFile = useCallback(
    async (file: File, existingLocalId?: string) => {
      if (!session) return;
      const localId = existingLocalId ?? `att_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const previewUrl = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
      if (existingLocalId) {
        updateAttachment(localId, { status: "uploading", error: undefined });
      } else {
        addAttachment({
          localId,
          filename: file.name,
          contentType: file.type || "application/octet-stream",
          sizeBytes: file.size,
          previewUrl,
          status: "uploading",
          rawFile: file,
        });
      }
      try {
        const uploaded = await uploadLibraryFile(session, file);
        updateAttachment(localId, { fileId: uploaded.file_id, status: "ready" });
      } catch (err) {
        updateAttachment(localId, {
          status: "error",
          error: err instanceof Error ? err.message : "上传失败",
        });
      }
    },
    [session, addAttachment, updateAttachment],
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
    if (!session) return;
    const picked = await modal.open(LibraryPickerModal, { session });
    if (!picked?.length) return;
    picked.forEach((f) => {
      addAttachment({
        localId: `lib_${f.file_id}`,
        fileId: f.file_id,
        filename: f.filename,
        contentType: f.content_type,
        sizeBytes: f.size_bytes,
        status: "ready",
      });
    });
  }, [session, modal, addAttachment]);

  const handleSend = useCallback(
    async (text: string, effort?: PromptEffort) => {
      if (!session) return;
      const readyIds = attachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if (!text.trim() && readyIds.length === 0) return;

      let convId = activeConversationId;
      let branchId = activeBranchId;
      if (!convId || !branchId) {
        const created = await createConversation(session, {
          model_id: selectedModelId,
          permission_mode: permissionMode,
        });
        convId = created.conversation_id;
        branchId = created.default_branch_id;
        setActiveConversation(convId, branchId);
        void queryClient.invalidateQueries({ queryKey: ["conversations", session.tenantId, session.workspaceId] });
      }

      setPromptInput("");
      clearAttachments();
      const run = await startRun(session, branchId, {
        prompt: text.trim(),
        attachment_ids: readyIds,
        model_id: selectedModelId,
        permission_mode: permissionMode,
        reasoning_effort: effort?.id,
      });
      void queryClient.invalidateQueries({ queryKey: ["messages", branchId] });
      setLiveTrace([]);
      beginRun(run.run_id);
      subscribeToRun(run.run_id, branchId, convId);
    },
    [
      session,
      attachments,
      activeConversationId,
      activeBranchId,
      selectedModelId,
      permissionMode,
      setActiveConversation,
      clearAttachments,
      beginRun,
      subscribeToRun,
      queryClient,
    ],
  );

  useEffect(() => {
    if (activeRunId && lastInteractionRun.current !== activeRunId) {
      lastInteractionRun.current = activeRunId;
      setInteractionBusy(false);
      setInteractionError(null);
      setInteractionReceipt(null);
    }
  }, [activeRunId]);

  useEffect(() => {
    setInteractionReceipt(null);
  }, [activeConversationId]);

  const handleApprovalSubmit = useCallback(
    async (decisions: ApprovalDecision[]) => {
      if (!session || !activeRunId || !activeBranchId || !activeConversationId || interactionBusy) return;
      const calls = pendingInteraction?.pending_tool_calls ?? [];
      if (!calls.length || decisions.length !== calls.length) return;

      const previousInteraction = pendingInteraction;
      setInteractionBusy(true);
      setInteractionError(null);
      setInteractionReceipt(null);
      setRunStatus("RUNNING", null);
      try {
        await submitApprovalDecisions(session, activeRunId, decisions);
        const approved = decisions.filter((item) => item.decision === "approve").length;
        const rejected = decisions.length - approved;
        setInteractionReceipt(
          `已允许 ${approved} 项操作${rejected > 0 ? `，拒绝 ${rejected} 项` : ""}`,
        );
        subscribeToRun(activeRunId, activeBranchId, activeConversationId);
      } catch (err) {
        setInteractionError(err instanceof Error ? err.message : "提交失败，请重试");
        setRunStatus("WAITING_APPROVAL", previousInteraction);
      } finally {
        setInteractionBusy(false);
      }
    },
    [
      session,
      activeRunId,
      activeBranchId,
      activeConversationId,
      pendingInteraction,
      interactionBusy,
      setRunStatus,
      subscribeToRun,
    ],
  );

  const handleHumanInputSubmit = useCallback(
    async (values: Record<string, unknown>, secrets: Record<string, string>) => {
      if (!session || !activeRunId || !activeBranchId || !activeConversationId || interactionBusy) return;
      const previousInteraction = pendingInteraction;
      setInteractionBusy(true);
      setInteractionError(null);
      setInteractionReceipt(null);
      setRunStatus("RUNNING", null);
      try {
        await submitHumanInput(session, activeRunId, values, secrets);
        setInteractionReceipt(Object.keys(secrets).length > 0 ? "已安全提交信息" : "已提交补充信息");
        subscribeToRun(activeRunId, activeBranchId, activeConversationId);
      } catch (err) {
        setInteractionError(err instanceof Error ? err.message : "提交失败，请重试");
        setRunStatus("WAITING_INPUT", previousInteraction);
      } finally {
        setInteractionBusy(false);
      }
    },
    [
      session,
      activeRunId,
      activeBranchId,
      activeConversationId,
      pendingInteraction,
      interactionBusy,
      setRunStatus,
      subscribeToRun,
    ],
  );

  const isRunning = activeRunStatus === "RUNNING" || activeRunStatus === "PREPARING" || activeRunStatus === "QUEUED";

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = Array.from(e.clipboardData.items);
    const pastedFiles = items
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((f): f is File => f !== null);
    if (pastedFiles.length > 0) {
      e.preventDefault();
      handleFilesSelected(pastedFiles);
    }
  };

  return (
    <div
      className="flex h-screen w-full gap-2 overflow-hidden bg-white p-2 text-neutral-900 dark:bg-black dark:text-neutral-100"
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setIsDragging(false);
        if (e.dataTransfer.files?.length) handleFilesSelected(e.dataTransfer.files);
      }}
    >
      {/* Left Sidebar */}
      <aside className="flex w-[320px] shrink-0 flex-col overflow-hidden rounded-[23px] bg-white xl:w-[360px] dark:bg-black">
        <div className="flex items-center justify-between px-4 py-3.5">
          <span className="text-sm font-semibold tracking-tight">Deep Agent</span>
          <div className="flex items-center gap-1">
            <Tooltip>
              <TooltipTrigger
                ref={searchButtonRef}
                type="button"
                aria-label="全局搜索"
                aria-keyshortcuts="Control+K Meta+K"
                onClick={() => {
                  commandReturnFocus.current =
                    document.activeElement instanceof HTMLElement ? document.activeElement : null;
                  setCommandOpen(true);
                }}
                className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <Search className="size-4" />
              </TooltipTrigger>
              <TooltipContent side="bottom">
                全局搜索
                <KbdGroup>
                  <Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd>
                  <Kbd>K</Kbd>
                </KbdGroup>
              </TooltipContent>
            </Tooltip>
            <button
              type="button"
              aria-label="Toggle theme"
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="size-[18px]"
              >
                <path stroke="none" d="M0 0h24v24H0z" fill="none" />
                <path d="M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0 -18 0" />
                <path d="M12 3l0 18" />
                <path d="M12 9l4.65 -4.65" />
                <path d="M12 14.3l7.37 -7.37" />
                <path d="M12 19.6l8.85 -8.85" />
              </svg>
            </button>
            <button
              type="button"
              aria-label="关于平台"
              onClick={() => void modal.open(AboutModal, {})}
              className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <Info className="size-4" />
            </button>
          </div>
        </div>

        <nav className="space-y-1 px-2.5">
          <button
            type="button"
            onClick={() => setActiveConversation(null, null)}
            className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium text-neutral-800 transition-colors hover:bg-neutral-200/60 dark:text-neutral-200 dark:hover:bg-neutral-800"
          >
            <MessageSquarePlus className="size-4" /> 新建对话
          </button>
          <button
            type="button"
            onClick={() => setActiveView(activeView === "library" ? "chat" : "library")}
            className={`flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium transition-colors ${
              activeView === "library"
                ? "bg-neutral-200/80 text-neutral-950 dark:bg-neutral-800 dark:text-white"
                : "text-neutral-700 hover:bg-neutral-200/60 dark:text-neutral-300 dark:hover:bg-neutral-800"
            }`}
          >
            <FolderOpen className="size-4" /> 文件库
          </button>
        </nav>

        <div className="mt-4 flex-1 overflow-y-auto px-2.5">
          <div className="px-3 pb-1.5 text-[11px] font-medium text-neutral-400">最近对话</div>
          <div className="space-y-0.5">
            {conversations.map((conv) => (
              <button
                key={conv.conversation_id}
                type="button"
                onClick={() => setActiveConversation(conv.conversation_id, conv.default_branch_id)}
                className={`block w-full truncate rounded-lg px-3 py-2 text-left text-sm transition-colors ${
                  activeConversationId === conv.conversation_id && activeView === "chat"
                    ? "bg-neutral-200/80 font-medium text-neutral-950 dark:bg-neutral-800 dark:text-white"
                    : "text-neutral-600 hover:bg-neutral-200/40 dark:text-neutral-400 dark:hover:bg-neutral-800/60"
                }`}
              >
                {conv.title}
              </button>
            ))}
          </div>
        </div>

        <div className="border-t border-neutral-200 px-4 py-3 text-xs text-neutral-500 dark:border-neutral-800">
          <div className="truncate font-medium text-neutral-800 dark:text-neutral-200">
            {session?.displayName ?? "正在连接..."}
          </div>
          <a
            href="https://www.rareui.com"
            target="_blank"
            rel="noopener noreferrer"
            className="mt-1 inline-block text-[11px] text-neutral-400 hover:underline"
          >
            UI by Rare UI
          </a>
        </div>
      </aside>

      {/* Main Workspace */}
      <main className="relative flex min-w-0 flex-1 flex-col">
        <div className="squircle-card relative z-0 flex h-full min-h-0 flex-col overflow-hidden rounded-[45px] bg-[#ebebeb] p-4 dark:bg-[#121212]">
        {isDragging && (
          <div className="pointer-events-none absolute inset-4 z-40 flex items-center justify-center rounded-2xl border-2 border-dashed border-neutral-400 bg-white/85 text-sm font-medium text-neutral-700 dark:bg-neutral-950/85 dark:text-neutral-200">
            释放文件以添加为附件
          </div>
        )}

        {activeView === "library" ? (
          <section className="mx-auto flex w-full max-w-4xl flex-1 flex-col overflow-y-auto p-8">
            <div className="mb-6 flex items-center justify-between">
              <h1 className="text-lg font-semibold">文件库</h1>
              <label className="cursor-pointer rounded-xl bg-neutral-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900">
                上传文件
                <input
                  type="file"
                  multiple
                  className="hidden"
                  onChange={(e) => {
                    if (e.target.files?.length) {
                      Promise.all(Array.from(e.target.files).map((f) => uploadLibraryFile(session!, f))).then(() =>
                        refetchLibrary(),
                      );
                    }
                  }}
                />
              </label>
            </div>
            <div className="divide-y divide-neutral-200 rounded-2xl border border-neutral-200 dark:divide-neutral-800 dark:border-neutral-800">
              {libraryFiles.length === 0 ? (
                <div className="py-12 text-center text-sm text-neutral-500">暂无文件</div>
              ) : (
                libraryFiles.map((file) => (
                  <div key={file.file_id} className="flex items-center justify-between px-4 py-3 text-sm">
                    <div className="flex min-w-0 items-center gap-3">
                      <FileText className="size-4 shrink-0 text-neutral-400" />
                      <span className="truncate font-medium">{file.filename}</span>
                      <span className="text-xs text-neutral-400">{Math.max(1, Math.round(file.size_bytes / 1024))} KB</span>
                    </div>
                    <button
                      type="button"
                      aria-label={`删除 ${file.filename}`}
                      onClick={() => void deleteLibraryFile(session!, file.file_id).then(() => refetchLibrary())}
                      className="rounded-lg p-1.5 text-neutral-400 hover:bg-neutral-100 hover:text-red-600 dark:hover:bg-neutral-800"
                    >
                      <Trash2 className="size-4" />
                    </button>
                  </div>
                ))
              )}
            </div>
          </section>
        ) : (
          <>
            {/* Conversation Stream */}
            <MessageScrollerProvider autoScroll defaultScrollPosition="end">
              <MessageScroller className="min-h-0 flex-1">
                <MessageScrollerViewport className="px-4 py-8" aria-label="对话消息">
                  <MessageScrollerContent className="mx-auto w-full max-w-3xl">
                {messages.length === 0 && !activeRunId && (
                  <MessageScrollerItem messageId="empty-state">
                  <div className="py-20 text-center">
                    <div className="mb-6 flex justify-center">
                      <FluidOrb size={92} color="#6366F1" />
                    </div>
                    <h1 className="text-2xl font-semibold tracking-tight text-neutral-900 dark:text-neutral-100">
                      今天要推进哪项任务？
                    </h1>
                  </div>
                  </MessageScrollerItem>
                )}

                {messages.map((msg) => (
                  <MessageScrollerItem
                    key={msg.node_id}
                    messageId={msg.node_id}
                    scrollAnchor={msg.role === "user" && msg.node_id === [...messages].reverse().find((item) => item.role === "user")?.node_id}
                  >
                  <div className={msg.role === "user" ? "flex justify-end" : "space-y-3"}>
                    {msg.role === "user" ? (
                      <div className="max-w-[80%] space-y-2 rounded-2xl bg-white px-4 py-3 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100">
                        {msg.attachments.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {msg.attachments.map((a) =>
                              a.content_type.startsWith("audio/") ? (
                                <VoiceAttachment key={a.file_id} session={session!} attachment={a} />
                              ) : (
                                <Attachment key={a.file_id} size="xs" className="max-w-[220px]">
                                  <AttachmentMedia>
                                    <FileText />
                                  </AttachmentMedia>
                                  <AttachmentContent>
                                    <AttachmentTitle>{a.filename}</AttachmentTitle>
                                    <AttachmentDescription>
                                      {a.content_type.split("/").pop()?.toUpperCase()} ·{" "}
                                      {Math.max(1, Math.round(a.size_bytes / 1024))} KB
                                    </AttachmentDescription>
                                  </AttachmentContent>
                                </Attachment>
                              ),
                            )}
                          </div>
                        )}
                        <div className="whitespace-pre-wrap">{msg.content}</div>
                      </div>
                    ) : (
                      <div className="space-y-3">
                        {msg.run_id && session && <RunTrace session={session} runId={msg.run_id} />}
                        {(sourcesByMessage.get(msg.node_id)?.length ?? 0) > 0 && (
                          <WebSearch
                            sources={sourcesByMessage.get(msg.node_id) ?? []}
                            status="done"
                            label={`引用了 ${sourcesByMessage.get(msg.node_id)?.length ?? 0} 个来源`}
                            defaultOpen={false}
                          />
                        )}
                        {msg.content.includes("|") && msg.content.includes("---") ? (
                          <div className="prose prose-sm dark:prose-invert max-w-none">
                            <Streamdown>{msg.content}</Streamdown>
                          </div>
                        ) : (
                          <StreamingResponse text={msg.content} status="done" actions />
                        )}
                        {/* Artifact cards generated by this run */}
                        {artifacts
                          .filter((art) => art.run_id === msg.run_id)
                          .map((art: ArtifactItem) => (
                            <button
                              key={art.artifact_id}
                              type="button"
                              onClick={() => setInspectedArtifact(art)}
                              className="flex items-center gap-3 rounded-xl border border-neutral-200 bg-neutral-50 px-3.5 py-2.5 text-left transition-colors hover:bg-neutral-100 dark:border-neutral-800 dark:bg-neutral-900 dark:hover:bg-neutral-800"
                            >
                              <FileText className="size-4 text-indigo-600" />
                              <div>
                                <div className="text-sm font-medium text-neutral-900 dark:text-neutral-100">
                                  {art.filename}
                                </div>
                                <div className="text-xs text-neutral-500">点击预览与下载 · v{art.latest_version}</div>
                              </div>
                            </button>
                          ))}
                      </div>
                    )}
                  </div>
                  </MessageScrollerItem>
                ))}

                {/* Active Run: Level 1 Single-Line AiStatus + Level 0 Streaming Response */}
                {activeRunId && (
                  <MessageScrollerItem messageId={`active-run-${activeRunId}`}>
                  <div className="space-y-3" data-testid="active-run-surface">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <AiStatus
                        state={mapPhaseToAiStatus(activityPhase, activeRunStatus)}
                        label={activitySummary || "正在处理任务"}
                      />
                      {isRunning && session && (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void sendRunCommand(session, activeRunId, "pause")}
                            className="inline-flex items-center gap-1 rounded-lg border border-neutral-200 px-2.5 py-1 text-xs text-neutral-600 hover:bg-neutral-100 dark:border-neutral-800 dark:text-neutral-300"
                          >
                            <Pause className="size-3" /> 暂停
                          </button>
                        </div>
                      )}
                      {activeRunStatus === "PAUSED" && session && (
                        <button
                          type="button"
                          onClick={() => {
                            void sendRunCommand(session, activeRunId, "continue").then(() => {
                              if (activeBranchId && activeConversationId) {
                                subscribeToRun(activeRunId, activeBranchId, activeConversationId);
                              }
                            });
                          }}
                          className="inline-flex items-center gap-1 rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white dark:bg-neutral-100 dark:text-neutral-900"
                        >
                          <Play className="size-3" /> 继续
                        </button>
                      )}
                    </div>

                    {session && (
                      <RunTrace session={session} runId={activeRunId} liveSteps={liveTrace} active={isRunning} />
                    )}

                    {(activeRunStatus === "WAITING_APPROVAL" || activeRunStatus === "WAITING_INPUT") && (
                      <InteractionHost
                        interaction={pendingInteraction}
                        busy={interactionBusy}
                        error={interactionError}
                        onApproval={(decisions) => void handleApprovalSubmit(decisions)}
                        onHumanInput={(values, secrets) => void handleHumanInputSubmit(values, secrets)}
                      />
                    )}

                    {streamingText && <StreamingResponse text={streamingText} status="streaming" actions={false} />}
                  </div>
                  </MessageScrollerItem>
                )}
                {interactionReceipt && (
                  <MessageScrollerItem messageId={`interaction-receipt-${activeRunId ?? "last"}`}>
                    <InteractionReceipt text={interactionReceipt} />
                  </MessageScrollerItem>
                )}
                  </MessageScrollerContent>
                </MessageScrollerViewport>
                <MessageScrollerButton />
              </MessageScroller>
            </MessageScrollerProvider>

            {/* Bottom Composer: ChatGPT-Style Attachment Tray + Rare UI PromptBox */}
            <div className="px-4 pb-6 pt-2" onPaste={handlePaste}>
              <div className="mx-auto w-full max-w-3xl">
                <AttachmentTray
                  attachments={attachments}
                  onRemove={removeAttachment}
                  onRetry={(att: ComposerAttachment) => {
                    if (att.rawFile) void uploadSingleFile(att.rawFile, att.localId);
                  }}
                />
                <PromptBox
                  className="mx-auto"
                  value={promptInput}
                  onValueChange={setPromptInput}
                  onSubmit={(prompt, effort) => void handleSend(prompt, effort)}
                  status={isRunning ? "streaming" : "idle"}
                  onStop={() => {
                    if (session && activeRunId) void sendRunCommand(session, activeRunId, "cancel");
                  }}
                  placeholder={["输入任务，或粘贴/拖拽文档开始协作...", "上传 Excel、Word、PDF 或图片进行分析..."]}
                  actions={
                    <div className="flex items-center gap-2">
                      <VoiceRecorderButton
                        disabled={!session}
                        onRecorded={(file) => void uploadSingleFile(file)}
                      />
                      <AttachmentMenuButton
                        onSelectLocalFiles={handleFilesSelected}
                        onOpenLibrary={() => void handleOpenLibraryPicker()}
                        disabled={!session}
                      />
                      <ModelPicker models={pickerModels} value={selectedModelId} onChange={setSelectedModelId} />
                      <Toggle
                        variant="outline"
                        size="sm"
                        pressed={permissionMode === "ask"}
                        onPressedChange={(pressed) => setPermissionMode(pressed ? "ask" : "allow")}
                        className="rounded-full px-2.5 text-xs"
                        title={permissionMode === "ask" ? "执行审批：询问" : "执行审批：允许（allow，不逐项确认）"}
                        aria-label="切换执行审批模式"
                      >
                        {permissionMode === "ask" ? "审批: 询问" : "审批: 允许"}
                      </Toggle>
                    </div>
                  }
                />
              </div>
            </div>
          </>
        )}
        </div>
      </main>

      {/* Optional Right Inspector — closed by default, opens only when user clicks an Artifact */}
      {session && inspectedArtifact && (
        <ArtifactInspector
          session={session}
          artifact={inspectedArtifact}
          onClose={() => setInspectedArtifact(null)}
        />
      )}

      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        conversations={conversations}
        files={libraryFiles}
        loading={conversationsLoading}
        error={conversationsError ? "无法加载对话" : null}
        onNewChat={() => setActiveConversation(null, null)}
        onOpenLibrary={() => setActiveView("library")}
        onToggleTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
        onAbout={() => void modal.open(AboutModal, {})}
        onSelectConversation={(conversation: ConversationItem) =>
          setActiveConversation(conversation.conversation_id, conversation.default_branch_id)
        }
        onSelectFile={(file) =>
          addAttachment({
            localId: `lib_${file.file_id}`,
            fileId: file.file_id,
            filename: file.filename,
            contentType: file.content_type,
            sizeBytes: file.size_bytes,
            status: "ready",
          })
        }
      />
    </div>
  );
}
