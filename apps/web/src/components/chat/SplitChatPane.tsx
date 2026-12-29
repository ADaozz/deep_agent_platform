"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Bot, Play, Square } from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import { AttachmentMenuButton, AttachmentTray } from "@/components/chat/AttachmentTray";
import {
  ChatAttachmentDeck,
  artifactToDeckItem,
  messageAttachmentToDeckItem,
  messageAttachmentToLibraryFile,
} from "@/components/chat/ChatAttachmentDeck";
import { InlineFailureStatus, sanitizeFailureDetail } from "@/components/chat/InlineFailureStatus";
import { ManagedComposerVeil } from "@/components/chat/ManagedTakeoverOverlay";
import { messageAttachments, MessageMedia } from "@/components/chat/MediaAttachment";
import { ExecutionDetailModal, MessageActionBar, MessageInfoModal } from "@/components/chat/MessageActionBar";
import { RunTrace } from "@/components/chat/RunTrace";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import type { CitationRef } from "@/components/citation/types";
import { InteractionHost, InteractionReceipt } from "@/components/interaction/InteractionHost";
import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { AiStatus, type AiStatusState } from "@/components/ui/ai-status";
import {
  MessageScroller,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { ModelPicker, type PickerModel } from "@/components/ui/model-picker";
import { PromptBox, type PromptEffort } from "@/components/ui/prompt-box";
import { ScrollToBottomButton } from "@/components/ui/scroll-to-bottom-button";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { BranchNavigation } from "@/features/conversation-graph/BranchNavigation";
import { ReferencedMessage } from "@/features/conversation-graph/BranchComparisonDialog";
import { WorkflowCard, extractWorkflowIds } from "@/features/workflows/WorkflowCard";
import { WorkflowPromptBlock, parseWorkflowPromptIntent } from "@/features/workflows/WorkflowPromptBlock";
import {
  type ArtifactItem,
  type AuthSession,
  type ConversationItem,
  type LibraryFile,
  type MessageAttachment,
  createConversation,
  fetchArtifacts,
  fetchBranches,
  fetchBranchRuns,
  fetchConversation,
  fetchMessages,
  forkBranch,
  redelegateConversation,
  retryRun,
  sendRunCommand,
  startRun,
  submitHumanInput,
  takeoverConversation,
  uploadLibraryFile,
} from "@/lib/api";
import { getTimeGreeting } from "@/lib/profile";
import { emptyRun, type ComposerAttachment, useWorkspaceStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import type { WorkspacePaneTarget } from "./multiPane";

function mapPhaseToAiStatus(phase: string, status: string | null): AiStatusState {
  if (status === "FAILED") return "error";
  if (status === "COMPLETED") return "done";
  if (phase === "searching") return "researching";
  if (phase === "writing") return "writing";
  if (phase === "reading" || phase === "executing" || phase === "subagents") return "analyzing";
  return "thinking";
}

function formatMessageTimestamp(iso: string): { label: string; full: string } {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return { label: "", full: "" };
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const full = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}:${pad(date.getSeconds())}`;
  return {
    label: sameDay ? hm : `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`,
    full,
  };
}

export interface SplitChatPaneProps {
  session: AuthSession;
  paneId: string;
  target: { kind: "chat-new" } | { kind: "chat"; conversationId: string; branchId: string | null };
  pickerModels: PickerModel[];
  selectedModelId: string;
  onChangeModelId: (modelId: string) => void;
  onTargetChange: (next: WorkspacePaneTarget) => void;
  onSubscribeToRun: (runId: string, branchId: string, conversationId: string, afterSequence?: number) => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
  onPreviewFile: (file: LibraryFile) => void;
  onPreviewArtifact: (artifact: ArtifactItem) => void;
  onOpenWorkflowCanvas: (workflowId: string, runId?: string | null) => void;
  onOpenGroup: (groupId: string) => void;
  onWorkflowsChanged: () => void;
}

export function SplitChatPane({
  session,
  paneId,
  target,
  pickerModels,
  selectedModelId,
  onChangeModelId,
  onTargetChange,
  onSubscribeToRun,
  onSelectCitation,
  onPreviewFile,
  onPreviewArtifact,
  onOpenWorkflowCanvas,
  onOpenGroup,
  onWorkflowsChanged,
}: SplitChatPaneProps) {
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const beginRun = useWorkspaceStore((s) => s.beginRun);
  const patchRun = useWorkspaceStore((s) => s.patchRun);

  const conversationId = target.kind === "chat" ? target.conversationId : null;

  const { data: conversationDetail, refetch: refetchDetail } = useQuery({
    queryKey: ["conversation-detail", session.tenantId, session.principalId, conversationId],
    queryFn: () => fetchConversation(session, conversationId!),
    enabled: Boolean(conversationId),
  });

  const { data: branches = [] } = useQuery({
    queryKey: ["branches", conversationId],
    queryFn: () => fetchBranches(session, conversationId!),
    enabled: Boolean(conversationId),
  });

  const resolvedBranchId = useMemo(() => {
    if (target.kind !== "chat") return null;
    if (target.branchId) return target.branchId;
    if (conversationDetail?.default_branch_id) return conversationDetail.default_branch_id;
    const def = branches.find((b) => b.is_default) ?? branches[0];
    return def?.branch_id ?? null;
  }, [target, conversationDetail?.default_branch_id, branches]);

  const { data: messages = [] } = useQuery({
    queryKey: ["messages", resolvedBranchId],
    queryFn: () => fetchMessages(session, resolvedBranchId!),
    enabled: Boolean(resolvedBranchId),
  });

  const { data: artifacts = [] } = useQuery({
    queryKey: ["artifacts", conversationId],
    queryFn: () => fetchArtifacts(session, conversationId!),
    enabled: Boolean(conversationId),
  });

  const branchRun = useWorkspaceStore((s) => (resolvedBranchId ? s.runs[resolvedBranchId] ?? emptyRun : emptyRun));
  const {
    activeRunId,
    activeRunStatus,
    streamingText,
    activitySummary,
    activityPhase,
    pendingInteraction,
    errorMessage: activeRunErrorMessage,
    retrying: retryingActiveRun,
    liveTrace,
  } = branchRun;

  // Rehydrate any already-running run for this branch when opening a conversation in a split pane.
  useEffect(() => {
    if (!conversationId || !resolvedBranchId) return;
    let cancelled = false;
    void fetchBranchRuns(session, resolvedBranchId)
      .then((branchRuns) => {
        if (cancelled || !branchRuns.length) return;
        const latest = branchRuns[0];
        if (
          latest.status === "QUEUED" ||
          latest.status === "RUNNING" ||
          latest.status === "WAITING_INPUT" ||
          latest.status === "PAUSED"
        ) {
          beginRun(resolvedBranchId, latest.run_id);
          patchRun(resolvedBranchId, latest.run_id, () => ({ activeRunStatus: latest.status }));
          onSubscribeToRun(latest.run_id, resolvedBranchId, conversationId);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [session, conversationId, resolvedBranchId, beginRun, patchRun, onSubscribeToRun]);

  const [promptInput, setPromptInput] = useState("");
  const [attachments, setAttachments] = useState<ComposerAttachment[]>([]);
  const [sending, setSending] = useState(false);
  const [noticeError, setNoticeError] = useState<string | null>(null);
  const [controlBusy, setControlBusy] = useState(false);
  const [interactionBusy, setInteractionBusy] = useState(false);
  const [interactionError, setInteractionError] = useState<string | null>(null);
  const [interactionReceipt, setInteractionReceipt] = useState<string | null>(null);
  const [awayFromBottom, setAwayFromBottom] = useState(false);
  const viewportRef = useRef<HTMLDivElement>(null);
  const initialScrolledRef = useRef<string | null>(null);

  const activeBranch = useMemo(
    () => branches.find((b) => b.branch_id === resolvedBranchId) ?? null,
    [branches, resolvedBranchId],
  );
  const archived = Boolean(activeBranch?.archived);

  const isRunning =
    activeRunStatus === "QUEUED" ||
    activeRunStatus === "RUNNING" ||
    activeRunStatus === "PREPARING" ||
    activeRunStatus === "EXECUTING" ||
    activeRunStatus === "RECOVERING";

  const isManagedSession = conversationDetail?.manager_kind === "group_agent";
  const isManagedByAgent = isManagedSession && conversationDetail?.control_owner === "agent";
  const isTakeoverActive =
    isManagedByAgent && (conversationDetail?.session_status === "running" || isRunning);
  const isManagedIdleLocked = isManagedByAgent && !isTakeoverActive;

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const el = viewportRef.current;
    if (!el) return;
    setAwayFromBottom(false);
    if (behavior === "smooth" && typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  useEffect(() => {
    initialScrolledRef.current = null;
    setAwayFromBottom(false);
  }, [resolvedBranchId]);

  useEffect(() => {
    if (!resolvedBranchId || messages.length === 0) return;
    if (initialScrolledRef.current === resolvedBranchId) return;
    initialScrolledRef.current = resolvedBranchId;
    scrollToBottom("auto");
    const raf = window.requestAnimationFrame(() => scrollToBottom("auto"));
    return () => window.cancelAnimationFrame(raf);
  }, [resolvedBranchId, messages.length, scrollToBottom]);

  const uploadSingleFile = useCallback(
    async (file: File, existingLocalId?: string) => {
      const localId = existingLocalId ?? `split_att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
      const upload = new AbortController();
      if (existingLocalId) {
        setAttachments((prev) =>
          prev.map((a) => (a.localId === localId ? { ...a, status: "uploading", error: undefined, upload } : a)),
        );
      } else {
        setAttachments((prev) => [
          ...prev,
          {
            localId,
            filename: file.name,
            contentType: file.type || "application/octet-stream",
            sizeBytes: file.size,
            previewUrl: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined,
            status: "uploading",
            rawFile: file,
            upload,
          },
        ]);
      }
      try {
        const uploaded = await uploadLibraryFile(session, file, upload.signal);
        setAttachments((prev) =>
          prev.map((a) =>
            a.localId === localId ? { ...a, fileId: uploaded.file_id, status: "ready", upload: undefined } : a,
          ),
        );
      } catch {
        if (upload.signal.aborted) return;
        setAttachments((prev) =>
          prev.map((a) =>
            a.localId === localId ? { ...a, status: "error", error: "上传失败", upload: undefined } : a,
          ),
        );
      }
    },
    [session],
  );

  const handleOpenLibraryPicker = useCallback(async () => {
    const picked = await modal.open(LibraryPickerModal, { session });
    if (!picked?.length) return;
    setAttachments((prev) => [
      ...prev,
      ...picked.map((f) => ({
        localId: `split_lib_${f.file_id}_${Date.now()}`,
        fileId: f.file_id,
        filename: f.filename,
        contentType: f.content_type,
        sizeBytes: f.size_bytes,
        status: "ready" as const,
      })),
    ]);
  }, [modal, session]);

  const handleSend = useCallback(
    async (rawText: string, effort?: PromptEffort) => {
      const text = rawText.trim();
      const readyIds = attachments.filter((a) => a.status === "ready" && a.fileId).map((a) => a.fileId!);
      if ((!text && readyIds.length === 0) || sending) return;
      setSending(true);
      setNoticeError(null);
      try {
        let targetConvId = conversationId;
        let targetBranchId = resolvedBranchId;
        if (!targetConvId || !targetBranchId) {
          const created = await createConversation(session, {
            title: text.slice(0, 40) || "新对话",
            model_id: selectedModelId,
          });
          targetConvId = created.conversation_id;
          targetBranchId = created.default_branch_id;
          onTargetChange({
            kind: "chat",
            conversationId: created.conversation_id,
            branchId: created.default_branch_id,
          });
          void queryClient.invalidateQueries({
            queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
          });
        }
        const idem = `split-${paneId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const run = await startRun(session, targetBranchId, {
          prompt: text,
          attachment_ids: readyIds,
          model_id: selectedModelId,
          reasoning_effort: effort?.id,
          idempotency_key: idem,
        });
        setAttachments([]);
        beginRun(targetBranchId, run.run_id);
        onSubscribeToRun(run.run_id, targetBranchId, targetConvId);
        void queryClient.invalidateQueries({ queryKey: ["messages", targetBranchId] });
      } catch (err) {
        const msg = err instanceof Error ? sanitizeFailureDetail(err.message) : null;
        setNoticeError(msg || "发送失败，请重试");
      } finally {
        setSending(false);
      }
    },
    [
      attachments,
      beginRun,
      conversationId,
      onSubscribeToRun,
      onTargetChange,
      paneId,
      queryClient,
      resolvedBranchId,
      selectedModelId,
      sending,
      session,
    ],
  );

  const handleRunControl = useCallback(
    async (command: "pause" | "continue" | "cancel") => {
      if (!activeRunId || !resolvedBranchId || !conversationId || controlBusy) return;
      setControlBusy(true);
      try {
        await sendRunCommand(session, activeRunId, command);
        if (command === "continue") {
          patchRun(resolvedBranchId, activeRunId, () => ({ activeRunStatus: "RECOVERING", pendingInteraction: null }));
          onSubscribeToRun(activeRunId, resolvedBranchId, conversationId);
        } else if (command === "cancel") {
          patchRun(resolvedBranchId, activeRunId, () => ({
            activeRunStatus: isRunning ? "CANCELLING" : "CANCELLED",
            pendingInteraction: null,
          }));
        }
      } catch (err) {
        setNoticeError(err instanceof Error ? err.message : "操作失败");
      } finally {
        setControlBusy(false);
      }
    },
    [activeRunId, resolvedBranchId, conversationId, controlBusy, session, patchRun, onSubscribeToRun, isRunning],
  );

  const handleSteer = useCallback(
    async (instruction: string) => {
      if (!activeRunId || !instruction.trim()) return;
      try {
        await sendRunCommand(session, activeRunId, "steer", { text: instruction.trim() });
      } catch (err) {
        setNoticeError(err instanceof Error ? err.message : "补充指令发送失败");
      }
    },
    [activeRunId, session],
  );

  const handleTakeover = useCallback(async () => {
    if (!conversationId || controlBusy) return;
    setControlBusy(true);
    try {
      await takeoverConversation(session, conversationId);
      await refetchDetail();
    } finally {
      setControlBusy(false);
    }
  }, [conversationId, controlBusy, session, refetchDetail]);

  const handleRedelegate = useCallback(async () => {
    if (!conversationId || controlBusy) return;
    setControlBusy(true);
    try {
      await redelegateConversation(session, conversationId);
      await refetchDetail();
    } finally {
      setControlBusy(false);
    }
  }, [conversationId, controlBusy, session, refetchDetail]);

  const handleFork = useCallback(
    async (nodeId: string) => {
      if (!conversationId || !resolvedBranchId) return;
      try {
        const created = await forkBranch(session, resolvedBranchId, nodeId, "");
        await queryClient.invalidateQueries({ queryKey: ["branches", conversationId] });
        onTargetChange({ kind: "chat", conversationId, branchId: created.branch_id });
      } catch {
        setNoticeError("未能创建分支");
      }
    },
    [conversationId, resolvedBranchId, session, queryClient, onTargetChange],
  );

  const handleHumanInputSubmit = useCallback(
    async (values: Record<string, unknown>, secrets: Record<string, string>) => {
      if (!activeRunId || !resolvedBranchId || !conversationId || interactionBusy) return;
      setInteractionBusy(true);
      setInteractionError(null);
      try {
        await submitHumanInput(session, activeRunId, values, secrets);
        patchRun(resolvedBranchId, activeRunId, () => ({ activeRunStatus: "RUNNING", pendingInteraction: null }));
        setInteractionReceipt("已提交补充信息");
        onSubscribeToRun(activeRunId, resolvedBranchId, conversationId);
      } catch {
        setInteractionError("提交失败，请重试");
      } finally {
        setInteractionBusy(false);
      }
    },
    [activeRunId, resolvedBranchId, conversationId, interactionBusy, session, patchRun, onSubscribeToRun],
  );

  const handleRetryActiveRun = useCallback(async () => {
    if (!activeRunId || !resolvedBranchId || !conversationId) return;
    patchRun(resolvedBranchId, activeRunId, () => ({ retrying: true }));
    try {
      const retried = await retryRun(session, activeRunId);
      beginRun(resolvedBranchId, retried.run_id);
      onSubscribeToRun(retried.run_id, resolvedBranchId, conversationId);
    } catch {
      patchRun(resolvedBranchId, activeRunId, () => ({ retrying: false }));
    }
  }, [activeRunId, resolvedBranchId, conversationId, patchRun, session, beginRun, onSubscribeToRun]);

  const renderUserBubble = (content: string, attList: MessageAttachment[]) => {
    const media = messageAttachments(attList);
    const { images, videos, audio: audioAtts, files: otherAtts } = media;
    const nonAudioAtts = [...images, ...videos, ...otherAtts];
    const useDeck = otherAtts.length > 0 || nonAudioAtts.length >= 2;
    const inlineMedia = useDeck
      ? { images: [], videos: [], audio: audioAtts, files: [], hasMedia: audioAtts.length > 0 }
      : media;
    const hasText = content.trim().length > 0;
    const workflowIntent = parseWorkflowPromptIntent(content);
    return (
      <div className="flex w-full flex-col items-end gap-2">
        {inlineMedia.hasMedia && (
          <div className="flex max-w-[88%] flex-col items-end gap-1.5">
            <MessageMedia session={session} media={inlineMedia} />
          </div>
        )}
        {useDeck && (
          <ChatAttachmentDeck
            session={session}
            items={nonAudioAtts.map(messageAttachmentToDeckItem)}
            align="end"
            onSelectItem={(item) => {
              const found = nonAudioAtts.find((a) => a.file_id === item.id);
              if (found) onPreviewFile(messageAttachmentToLibraryFile(found, session.workspaceId));
            }}
          />
        )}
        {workflowIntent ? (
          <div className="max-w-[88%]">
            <WorkflowPromptBlock body={workflowIntent.body} />
          </div>
        ) : (
          hasText && (
            <div className="max-w-[88%] rounded-2xl bg-white px-3.5 py-2.5 text-sm leading-relaxed text-neutral-900 shadow-sm dark:bg-neutral-800 dark:text-neutral-100">
              <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{content}</div>
            </div>
          )
        )}
      </div>
    );
  };

  return (
    <div
      data-testid={`split-chat-pane-${paneId}`}
      className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
    >
      {isManagedSession && conversationDetail && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/50 px-3 py-1.5 text-xs">
          <div className="flex min-w-0 items-center gap-1.5">
            {conversationDetail.manager_group_id && (
              <button
                type="button"
                onClick={() => onOpenGroup(conversationDetail.manager_group_id!)}
                className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <ArrowLeft className="size-3" />
                <span className="max-w-[90px] truncate">{conversationDetail.group_name || "群聊"}</span>
              </button>
            )}
            <Bot className="size-3.5 shrink-0 text-indigo-500" />
            <span className="truncate font-medium text-foreground">
              {conversationDetail.agent_name || "群组角色"}
            </span>
          </div>
          {!isManagedByAgent && (
            <button
              type="button"
              disabled={controlBusy}
              onClick={() => void handleRedelegate()}
              className="shrink-0 cursor-pointer rounded-full border border-border/80 bg-background/80 px-2.5 py-0.5 text-[11px] font-medium text-foreground hover:bg-muted disabled:opacity-50"
            >
              交回托管
            </button>
          )}
        </div>
      )}

      {conversationId && resolvedBranchId && branches.length > 1 && (
        <BranchNavigation
          key={conversationId}
          session={session}
          conversation={conversationId}
          branches={branches}
          current={resolvedBranchId}
          select={(id) => onTargetChange({ kind: "chat", conversationId, branchId: id })}
          waiting={new Set()}
          running={new Set()}
        />
      )}

      <div className="relative min-h-0 flex-1 overflow-hidden">
        <div
          className="size-full overflow-hidden"
          style={{
            WebkitMaskImage:
              "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.22) 14px, #000 32px)",
            maskImage:
              "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.22) 14px, #000 32px)",
          }}
        >
          <MessageScrollerProvider key={resolvedBranchId ?? paneId} autoScroll defaultScrollPosition="end">
            <MessageScroller className="size-full">
              <MessageScrollerViewport
                ref={viewportRef}
                onScroll={() => {
                  const el = viewportRef.current;
                  if (!el) return;
                  setAwayFromBottom(el.scrollHeight - el.scrollTop - el.clientHeight >= 72);
                }}
                className="dap-chat-selectable px-3 pt-6 pb-6 sm:px-4"
                aria-label="分屏对话消息"
              >
                <MessageScrollerContent className="mx-auto w-full max-w-2xl">
                  {messages.length === 0 && !activeRunId && (
                    <MessageScrollerItem messageId="split-empty">
                      <div className="py-[min(12dvh,4.5rem)] text-center">
                        <h2 className="text-lg font-semibold tracking-tight text-foreground">
                          {session.displayName ? `${getTimeGreeting()}，${session.displayName}` : getTimeGreeting()}
                        </h2>
                        <p className="mt-1.5 text-xs text-muted-foreground">在这个窗口中开始新任务</p>
                      </div>
                    </MessageScrollerItem>
                  )}

                  {messages.map((msg) => (
                    <MessageScrollerItem key={msg.node_id} messageId={msg.node_id}>
                      <div className="group/message">
                        <div className={msg.role === "user" ? "flex justify-end" : "space-y-2.5"}>
                          {msg.role === "system" && msg.references ? (
                            <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                              引用分支
                              {Object.entries(msg.references).map(([id, node]) => {
                                const branch = branches.find((b) => b.branch_id === id);
                                return (
                                  branch && (
                                    <button
                                      key={id}
                                      type="button"
                                      className="rounded-full border px-2.5 py-0.5 hover:bg-muted"
                                      onClick={() => void modal.open(ReferencedMessage, { session, branch, node })}
                                    >
                                      {branch.is_default ? "主干" : branch.name}
                                    </button>
                                  )
                                );
                              })}
                            </div>
                          ) : msg.role === "user" ? (
                            renderUserBubble(msg.content, msg.attachments)
                          ) : (
                            <div className="space-y-2.5">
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
                              {extractWorkflowIds(msg.content).map((wfId) => (
                                <WorkflowCard
                                  key={wfId}
                                  session={session}
                                  workflowId={wfId}
                                  onOpenCanvas={(id, runId) => onOpenWorkflowCanvas(id, runId)}
                                  onWorkflowChanged={onWorkflowsChanged}
                                />
                              ))}
                              {(() => {
                                const runArts = artifacts.filter((a) => a.run_id === msg.run_id);
                                if (runArts.length === 0) return null;
                                return (
                                  <ChatAttachmentDeck
                                    session={session}
                                    items={runArts.map(artifactToDeckItem)}
                                    align="start"
                                    onSelectItem={(item) => {
                                      const art = runArts.find((a) => a.artifact_id === item.id);
                                      if (art) onPreviewArtifact(art);
                                    }}
                                  />
                                );
                              })()}
                            </div>
                          )}
                        </div>
                        {msg.role !== "system" && (() => {
                          const ts = formatMessageTimestamp(msg.created_at);
                          return (
                            <MessageActionBar
                              msg={msg}
                              timestamp={ts}
                              onFork={(nodeId) => void handleFork(nodeId)}
                              onInspectExecution={(m) => {
                                if (!m.run_id) return;
                                void modal.open(ExecutionDetailModal, {
                                  session,
                                  runId: m.run_id,
                                  durationMs: m.duration_ms,
                                });
                              }}
                              onShowInfo={(m) => {
                                void modal.open(MessageInfoModal, { msg: m, fullTimestamp: ts.full });
                              }}
                            />
                          );
                        })()}
                      </div>
                    </MessageScrollerItem>
                  ))}

                  {activeRunId && !messages.some((m) => m.role === "assistant" && m.run_id === activeRunId) && (
                    <MessageScrollerItem messageId={`split-active-${activeRunId}`}>
                      <div className="space-y-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          {isRunning ? (
                            liveTrace.length === 0 ? (
                              <AiStatus
                                state={mapPhaseToAiStatus(activityPhase, activeRunStatus)}
                                label={activitySummary || "执行中···"}
                                className="h-6 gap-1.5 text-xs"
                              />
                            ) : (
                              <div className="min-w-0 flex-1">
                                {!pendingInteraction && (
                                  <RunTrace
                                    session={session}
                                    runId={activeRunId}
                                    liveItems={liveTrace}
                                    active={isRunning}
                                    onSelectSource={onSelectCitation}
                                  />
                                )}
                              </div>
                            )
                          ) : !pendingInteraction && activeRunStatus !== "FAILED" ? (
                            <span role="status" className="text-xs text-muted-foreground">
                              {activeRunStatus === "PAUSED"
                                ? "任务已暂停"
                                : activeRunStatus === "CANCELLED"
                                  ? "任务已取消"
                                  : activitySummary}
                            </span>
                          ) : null}

                          {activeRunStatus === "PAUSED" && (
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                disabled={controlBusy}
                                onClick={() => void handleRunControl("continue")}
                                className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-foreground px-2 py-1 text-xs font-medium text-background disabled:opacity-50"
                              >
                                <Play className="size-3" /> 继续
                              </button>
                              <button
                                type="button"
                                disabled={controlBusy}
                                onClick={() => void handleRunControl("cancel")}
                                className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-muted disabled:opacity-50"
                              >
                                <Square className="size-3" /> 取消
                              </button>
                            </div>
                          )}
                        </div>

                        {activeRunStatus === "WAITING_INPUT" && (
                          <InteractionHost
                            key={activeRunId}
                            interaction={pendingInteraction}
                            busy={interactionBusy}
                            error={interactionError}
                            onHumanInput={(v, s) => void handleHumanInputSubmit(v, s)}
                          />
                        )}

                        {streamingText && <StreamingResponse text={streamingText} status="streaming" actions={false} />}

                        {!isRunning && !pendingInteraction && activeRunStatus === "FAILED" && (
                          <InlineFailureStatus
                            label="未能生成回复"
                            actionLabel="重新生成"
                            retrying={retryingActiveRun}
                            detail={activeRunErrorMessage}
                            onRetry={() => void handleRetryActiveRun()}
                          />
                        )}
                      </div>
                    </MessageScrollerItem>
                  )}

                  {interactionReceipt && (
                    <MessageScrollerItem messageId={`split-receipt-${activeRunId ?? "last"}`}>
                      <InteractionReceipt text={interactionReceipt} />
                    </MessageScrollerItem>
                  )}
                </MessageScrollerContent>
              </MessageScrollerViewport>
            </MessageScroller>
          </MessageScrollerProvider>
        </div>
      </div>

      <div
        className="shrink-0 px-2.5 pt-1 pb-2.5 sm:px-3.5"
        onPaste={(e) => {
          const files = Array.from(e.clipboardData.items)
            .filter((i) => i.kind === "file")
            .map((i) => i.getAsFile())
            .filter((f): f is File => f !== null);
          if (files.length > 0) {
            e.preventDefault();
            files.forEach((f) => void uploadSingleFile(f));
          }
        }}
      >
        <div className="relative mx-auto w-full max-w-2xl">
          <ScrollToBottomButton visible={awayFromBottom} onClick={() => scrollToBottom("smooth")} />
          <AttachmentTray
            attachments={attachments}
            onRemove={(localId) => setAttachments((prev) => prev.filter((a) => a.localId !== localId))}
            onRetry={(att) => {
              if (att.rawFile) void uploadSingleFile(att.rawFile, att.localId);
            }}
          />
          {noticeError && (
            <p role="alert" className="mb-1.5 text-center text-xs text-destructive/80">
              {noticeError}
            </p>
          )}
          <div className="relative">
            <PromptBox
              disabled={
                archived ||
                sending ||
                Boolean(pendingInteraction) ||
                activeRunStatus === "PAUSED" ||
                attachments.some((a) => a.status !== "ready") ||
                isTakeoverActive ||
                isManagedIdleLocked
              }
              allowEmpty={attachments.some((a) => a.status === "ready")}
              value={promptInput}
              onValueChange={setPromptInput}
              status={isRunning && !isTakeoverActive ? "streaming" : "idle"}
              onSteer={!isTakeoverActive && isRunning && activeRunId ? (txt) => void handleSteer(txt) : undefined}
              onStop={() => {
                if (activeRunId) void handleRunControl("cancel");
              }}
              onSubmit={async (txt, effort) => {
                await handleSend(txt, effort);
              }}
              placeholder={isRunning ? "输入补充指令…" : "输入任务或添加文件"}
              hint="长按选择思考深度"
              actions={
                <div className="flex w-full min-w-0 items-center gap-1">
                  <ModelPicker models={pickerModels} value={selectedModelId} onChange={onChangeModelId} />
                </div>
              }
              voiceAction={
                <VoiceRecorderButton
                  disabled={isTakeoverActive || isManagedIdleLocked}
                  onRecorded={(file) => void uploadSingleFile(file)}
                />
              }
              plusAction={
                <AttachmentMenuButton
                  onSelectLocalFiles={(files) => Array.from(files).forEach((f) => void uploadSingleFile(f))}
                  onOpenLibrary={() => void handleOpenLibraryPicker()}
                  globalMemoryEnabled={false}
                  onToggleGlobalMemory={() => {}}
                  disabled={isTakeoverActive || isManagedIdleLocked}
                />
              }
            />
            <ManagedComposerVeil
              active={isTakeoverActive || isManagedIdleLocked}
              mode={isTakeoverActive ? "active" : "idle"}
              agentName={conversationDetail?.agent_name}
              busy={controlBusy}
              canTerminate={isTakeoverActive && isRunning && Boolean(activeRunId)}
              onTakeover={() => void handleTakeover()}
              onTerminate={() => void handleRunControl("cancel")}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
