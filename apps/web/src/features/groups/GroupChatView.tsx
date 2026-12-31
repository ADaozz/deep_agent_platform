"use client";

import { useStore } from "zustand";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowUp, AtSign, Bot, ChevronRight, Loader2, Paperclip, Plus, Square, Users, X } from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { MessageFocus } from "@/components/chat/useChatOpeningScroll";
import { ChatSelectionToolbar, QuoteCommentModal, type SelectionQuoteContext } from "@/components/chat/ChatSelectionActions";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import type { CitationRef } from "@/components/citation/types";
import { useOptionalModalHost } from "@/components/modal/ModalHost";
import { ScrollToBottomButton } from "@/components/ui/scroll-to-bottom-button";
import { UserAvatar } from "@/components/ui/user-avatar";
import { buildParticipantToneMap, getAgentAvatarTone } from "@/features/groups/agentAvatar";
import {
  type AuthSession,
  type GroupMessageItem,
  type LibraryFile,
  groupsApi,
  uploadLibraryFile,
} from "@/lib/api";
import { timelinePosition, restoreTimeline, type TimelinePosition } from "./groupPosition";
import { GroupActivityPanel } from "./GroupActivityPanel";
import { ACTIVE_TASK_STATUSES, displayedSessionTasks, groupKeys, useGroupFeed } from "./groupFeed";
import { useDismiss } from "@/components/ui/useDismiss";
import { GroupComposerReplyBar } from "./GroupReplyQuote";
import type { BlockActions } from "./GroupMessageBlocks";
import { createGroupComposer, newGroupSubmissionKey } from "./groupSubmission";
import { GroupTimeline } from "./GroupTimeline";

function formatTaskError(raw: string): string {
  if (/model is not configured/i.test(raw)) {
    return "尚未配置可用模型，请前往「设置 → 高级与管理 → 模型服务」配置后再试。";
  }
  return `Agent 执行失败：${raw}`;
}

interface GroupViewMemory {
  composer: ReturnType<typeof createGroupComposer>;
  selection: [number, number];
  position: TimelinePosition;
  expanded: string[];
  selectedBlock?: string;
}

interface GroupChatProps extends BlockActions {
  session: AuthSession;
  groupId: string;
  compactHeader?: boolean;
  messageFocus?: MessageFocus;
  pendingAttachment?: LibraryFile | null;
  onConsumePendingAttachment?: () => void;
  onOpenDrawer: () => void;
  onBackToGroups?: () => void;
  onOpenModelSettings?: () => void;
  onInspectRun?: (runId: string) => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
}

export function GroupChatView(props: GroupChatProps) {
  const client = useQueryClient();
  const viewKey = useMemo(() => groupKeys(props.session, props.groupId).view, [props.session, props.groupId]);
  const scope = JSON.stringify(viewKey);
  const [snapshot, setSnapshot] = useState<{ scope: string; viewKey: string[]; saved?: GroupViewMemory }>();

  // Opening the first split replaces the old group in one commit. Its cleanup writes the draft after render.
  useLayoutEffect(() => {
    if (snapshot?.scope === scope) return;
    setSnapshot({ scope, viewKey, saved: client.getQueryData<GroupViewMemory>(viewKey) });
  }, [client, scope, snapshot, viewKey]);

  if (snapshot?.scope !== scope) return null;
  return <GroupChatSession key={scope} {...props} viewKey={snapshot.viewKey} saved={snapshot.saved} />;
}

function GroupChatSession({
  session,
  groupId,
  compactHeader = false,
  messageFocus,
  pendingAttachment,
  onConsumePendingAttachment,
  onOpenDrawer,
  onBackToGroups,
  onOpenModelSettings,
  onInspectRun,
  onOpenManagedSession, onOpenResource, canSplit,
  onSelectCitation, viewKey, saved,
}: GroupChatProps & { viewKey: string[]; saved?: GroupViewMemory }) {
  const modal = useOptionalModalHost();
  const client = useQueryClient();
  const [composer] = useState(() => saved?.composer ?? createGroupComposer());
  const { draft: { input, attachedFiles, replyId }, sending } = useStore(composer.store);
  const [stopping, setStopping] = useState(false);
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [composerFocused, setComposerFocused] = useState(false);
  const composerRef = useRef<HTMLFormElement | null>(null);
  const [activityPanelOpen, setActivityPanelOpen] = useState(false);
  const [hasUnreadNewMessages, setHasUnreadNewMessages] = useState(false);
  const [isAwayFromBottom, setIsAwayFromBottom] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorIsModelMissing, setErrorIsModelMissing] = useState(false);
  const [uploading, setUploading] = useState(false);

  useEffect(() => {
    if (!pendingAttachment) return;
    const files = composer.store.getState().draft.attachedFiles;
    if (!files.some(f => f.file_id === pendingAttachment.file_id)) {
      composer.edit({ attachedFiles: [...files, pendingAttachment] });
    }
    onConsumePendingAttachment?.();
    inputRef.current?.focus();
  }, [composer, pendingAttachment, onConsumePendingAttachment]);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [highlightState, setHighlightState] = useState<{ nodeId: string; seq: number } | null>(null);
  const highlightSeqRef = useRef(0);
  const highlightTimerRef = useRef<number | undefined>(undefined);
  const msgRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const isNearBottomRef = useRef(true);
  const positionRef = useRef<TimelinePosition | undefined>(saved?.position);
  const selectedRef = useRef(saved?.selectedBlock);
  const [selectedBlock, setSelectedBlock] = useState(saved?.selectedBlock);
  const selectBlock = useCallback((id: string) => {
    selectedRef.current = id;
    setSelectedBlock(id);
    const list = scrollContainerRef.current;
    if (list) positionRef.current = timelinePosition(list, msgRefs.current, id);
  }, []);
  const initialScrolledGroupRef = useRef<string | null>(null);

  const {
    detail, detailLoading, detailErrObj, refetchDetail, queryKey, messages, messagesLoading,
    refetchMessages, tasks, refetchTasks, managedSessions, hasMoreTasks, loadingMoreTasks, handleLoadMoreTasks,
  } = useGroupFeed(session, groupId);

  const replyTo = replyId ? messages.find(m => m.node_id === replyId) ?? null : null;
  const ready = Boolean(detail?.group);
  useLayoutEffect(() => {
    const list = scrollContainerRef.current;
    const textarea = inputRef.current;
    if (!ready || !list || !textarea) return;
    if (saved) textarea.setSelectionRange(...saved.selection);
    return () => {
      client.setQueryData<GroupViewMemory>(viewKey, {
        composer,
        selection: [textarea.selectionStart, textarea.selectionEnd],
        position: timelinePosition(list, msgRefs.current, selectedRef.current),
        selectedBlock: selectedRef.current,
        expanded: Array.from(list.querySelectorAll("details[open][data-task-group]"), el => el.getAttribute("data-task-group")!),
      });
    };
  }, [client, composer, ready, saved, viewKey]);

  // Auto-grow single-line composer textarea as input wraps.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  }, [input, ready]);

  const scrollToLatest = useCallback((behavior: ScrollBehavior = "smooth") => {
    const el = scrollContainerRef.current;
    if (!el) return;
    isNearBottomRef.current = true;
    setIsAwayFromBottom(false);
    setHasUnreadNewMessages(false);
    if (behavior === "smooth" && typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  useLayoutEffect(() => {
    const list = scrollContainerRef.current;
    if (!list || messagesLoading || messages.length === 0) return;
    if (initialScrolledGroupRef.current === groupId) return;
    initialScrolledGroupRef.current = groupId;
    if (saved) {
      for (const group of list.querySelectorAll<HTMLDetailsElement>("details[data-task-group]")) {
        group.open = saved.expanded.includes(group.dataset.taskGroup!);
      }
      restoreTimeline(list, msgRefs.current, saved.position);
      isNearBottomRef.current = list.scrollHeight - list.clientHeight - list.scrollTop < 72;
      setIsAwayFromBottom(!isNearBottomRef.current);
      return;
    }
    scrollToLatest("auto");
    const raf = window.requestAnimationFrame(() => {
      scrollToLatest("auto");
    });
    return () => window.cancelAnimationFrame(raf);
  }, [groupId, ready, saved, messagesLoading, messages, scrollToLatest]);

  useLayoutEffect(() => {
    const list = scrollContainerRef.current;
    if (!ready || !list || messagesLoading) return;
    positionRef.current = timelinePosition(list, msgRefs.current, selectedRef.current);
    const observer = new ResizeObserver(() => {
      if (!list.clientHeight || !positionRef.current) return;
      restoreTimeline(list, msgRefs.current, positionRef.current);
    });
    observer.observe(list);
    // Expanding a task group can move the last message before the pane itself resizes.
    if (list.firstElementChild) observer.observe(list.firstElementChild);
    return () => observer.disconnect();
  }, [ready, messagesLoading]);

  const prevLatestMsgIdRef = useRef<string | null>(null);
  const latestMessageId = messages.length > 0 ? messages[messages.length - 1].node_id : null;

  // Track new messages arriving by latest node_id (not length, which caps at 200!).
  useEffect(() => {
    const prev = prevLatestMsgIdRef.current;
    prevLatestMsgIdRef.current = latestMessageId;
    if (prev === null || latestMessageId === null || latestMessageId === prev) return;
    if (isNearBottomRef.current) {
      scrollToLatest("smooth");
    } else {
      setHasUnreadNewMessages(true);
    }
  }, [latestMessageId, scrollToLatest]);

  const handleTimelineScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    positionRef.current = timelinePosition(el, msgRefs.current, selectedRef.current);
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom < 72;
    isNearBottomRef.current = nearBottom;
    setIsAwayFromBottom(!nearBottom);
    if (nearBottom) {
      setHasUnreadNewMessages(false);
    }
  }, []);

  useEffect(() => {
    if (!composerFocused) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (composerRef.current?.contains(target)) return;
      if (target.closest("[data-group-floating-popover], [role='menu'], [role='listbox'], [role='dialog']")) return;
      setComposerFocused(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [composerFocused]);

  useDismiss(plusMenuOpen, "[data-group-floating-popover]", () => setPlusMenuOpen(false));
  useDismiss(activityPanelOpen, "[data-group-activity-panel], [data-group-activity-trigger]", () => setActivityPanelOpen(false));

  useEffect(() => () => window.clearTimeout(highlightTimerRef.current), []);

  const group = detail?.group;
  const members = detail?.members ?? [];
  const agents = detail?.agents ?? [];
  const agentToneMap = useMemo(() => buildParticipantToneMap(agents, members), [agents, members]);

  const allMentionCandidates = useMemo(
    () => [
      ...agents
        .filter((a) => a.enabled)
        .map((a) => ({
          id: a.agent_id,
          name: a.name,
          subtitle: a.role_description || "协作 Agent",
          kind: "agent" as const,
        })),
      ...members
        .filter((m) => m.principal_id !== session.principalId)
        .map((m) => ({
          id: m.principal_id,
          name: m.display_name || m.email.split("@")[0] || m.principal_id,
          subtitle: m.email || "成员",
          kind: "user" as const,
        })),
    ],
    [agents, members, session.principalId],
  );

  const mentionCandidates = useMemo(() => {
    if (mentionQuery === null) return [];
    const q = mentionQuery.trim().toLowerCase();
    if (!q) return allMentionCandidates;
    return allMentionCandidates.filter((item) => item.name.toLowerCase().includes(q));
  }, [allMentionCandidates, mentionQuery]);

  const handleInputChange = (val: string) => {
    composer.edit({ input: val });
    const match = val.match(/(?:^|\s)@([^\s@]*)$/);
    setMentionQuery(match ? match[1] : null);
  };

  const insertMention = (name: string) => {
    const replaced = input.replace(/(^|\s)@([^\s@]*)$/, `$1@${name} `);
    composer.edit({ input: replaced });
    setMentionQuery(null);
    inputRef.current?.focus();
  };

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    setError(null);
    try {
      const uploaded = await Promise.all(Array.from(files).map((f) => uploadLibraryFile(session, f)));
      composer.edit({ attachedFiles: [...composer.store.getState().draft.attachedFiles, ...uploaded] });
    } catch {
      setError("文件上传失败，请重试");
    } finally {
      setUploading(false);
    }
  };

  const handleJumpToMessage = useCallback((nodeId: string) => {
    const el = msgRefs.current.get(nodeId);
    if (!el) return;
    const prefersReduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const scroller = scrollContainerRef.current;
    const bubbleEl = (el.querySelector(`[data-testid="group-bubble-${nodeId}"]`) as HTMLElement | null) ?? el;
    let needsScroll = true;
    if (scroller) {
      const cRect = scroller.getBoundingClientRect();
      const tRect = bubbleEl.getBoundingClientRect();
      if (cRect.height > 0 && tRect.height > 0) {
        // Account for the 132px top scroll-edge fade mask so partially faded messages still center smoothly.
        const safeTop = cRect.top + Math.min(132, cRect.height * 0.25);
        const safeBottom = cRect.bottom - 20;
        const safeHeight = Math.max(0, safeBottom - safeTop);
        const midY = safeTop + safeHeight / 2;
        const fullyVisible = tRect.top >= safeTop && tRect.bottom <= safeBottom;
        const tallAndCentered = tRect.height >= safeHeight && tRect.top <= midY && tRect.bottom >= midY;
        if (fullyVisible || tallAndCentered) {
          needsScroll = false;
        }
      }
    }
    if (needsScroll) {
      bubbleEl.scrollIntoView?.({ behavior: prefersReduced ? "auto" : "smooth", block: "center" });
    }

    const nextSeq = ++highlightSeqRef.current;
    setHighlightState({ nodeId, seq: nextSeq });
    window.clearTimeout(highlightTimerRef.current);
    highlightTimerRef.current = window.setTimeout(() => {
      setHighlightState((cur) => (cur?.seq === nextSeq ? null : cur));
    }, prefersReduced ? 950 : 1600);
  }, []);

  useEffect(() => {
    const target = messageFocus?.resource;
    if (!ready || messagesLoading || target?.type !== "group" || target.id !== groupId || !target.message_id) return;
    const frame = window.requestAnimationFrame(() => {
      handleJumpToMessage(target.message_id!);
      messageFocus?.consume();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [ready, messagesLoading, messageFocus, groupId, handleJumpToMessage]);

  const handleMentionSender = useCallback((senderName: string) => {
    const text = composer.store.getState().draft.input;
    composer.edit({ input: `${text}${text && !text.endsWith(" ") ? " " : ""}@${senderName} ` });
    inputRef.current?.focus();
  }, [composer]);

  const handleStartReply = useCallback((msg: GroupMessageItem) => {
    composer.edit({ replyId: msg.node_id });
    setComposerFocused(true);
    inputRef.current?.focus();
  }, [composer]);

  const quoteDialog = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => { quoteDialog.current?.abort(); }, [ready]);

  const handleOpenQuoteComment = useCallback(
    (ctx: SelectionQuoteContext) => {
      if (!modal || group?.archived) return;
      quoteDialog.current?.abort();
      const dialog = new AbortController();
      quoteDialog.current = dialog;
      let attempt: { content: string; key: string } | undefined;
      void modal.open(QuoteCommentModal, {
        quoteText: ctx.text,
        mentionCandidates: allMentionCandidates,
        currentUserPrincipalId: session.principalId,
        agentToneMap,
        onSend: async (formatted: string) => {
          setError(null);
          setErrorIsModelMissing(false);
          if (attempt?.content !== formatted) attempt = { content: formatted, key: newGroupSubmissionKey() };
          const res = await groupsApi(session).postMessage(groupId, {
            idempotency_key: attempt.key,
            content: formatted,
            reply_to_node_id: ctx.nodeId ?? null,
            attachment_ids: [],
            trigger_agents: true,
          });
          attempt = undefined;
          if (dialog.signal.aborted) return;
          const failedTask = res.tasks?.find((t) => t.status === "FAILED" && t.error_message);
          if (failedTask?.error_message) {
            setErrorIsModelMissing(/model is not configured/i.test(failedTask.error_message));
            setError(formatTaskError(failedTask.error_message));
          }
          await Promise.all([refetchMessages(), refetchTasks()]);
          scrollToLatest("smooth");
        },
      }, { signal: dialog.signal }).finally(() => {
        if (quoteDialog.current === dialog) quoteDialog.current = null;
      });
    },
    [
      modal,
      group?.archived,
      allMentionCandidates,
      session,
      agentToneMap,
      groupId,
      refetchMessages,
      refetchTasks,
      scrollToLatest,
    ],
  );

  const handleSend = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (sending || (!input.trim() && !attachedFiles.length)) return;
    setMentionQuery(null);
    setError(null);
    setErrorIsModelMissing(false);
    try {
      const res = await composer.send((draft, key) => groupsApi(session).postMessage(groupId, {
        idempotency_key: key,
        content: draft.input.trim(),
        reply_to_node_id: draft.replyId,
        attachment_ids: draft.attachedFiles.map(f => f.file_id),
        trigger_agents: true,
      }));
      if (!res) return;
      const failedTask = res.tasks?.find((t) => t.status === "FAILED" && t.error_message);
      if (failedTask?.error_message) {
        setErrorIsModelMissing(/model is not configured/i.test(failedTask.error_message));
        setError(formatTaskError(failedTask.error_message));
      }
      await Promise.all([refetchMessages(), refetchTasks()]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "消息发送失败";
      setErrorIsModelMissing(/model is not configured/i.test(msg));
      setError(msg);
      await refetchMessages();
    }
  };

  const activeTasks = useMemo(
    () => tasks.filter((t) => ACTIVE_TASK_STATUSES.has(t.status)),
    [tasks],
  );
  const runningAgentCount = activeTasks.length;
  const isExecuting = runningAgentCount > 0 || sending;
  const displayedTasks = useMemo(() => displayedSessionTasks(messages), [messages]);
  const showExecutionStatus = isExecuting && (
    isAwayFromBottom || sending || activeTasks.some(task => !displayedTasks.has(task.task_id))
  );

  const handleStopTasks = async () => {
    if (stopping) return;
    setStopping(true);
    try {
      await groupsApi(session).stopTasks(groupId);
      await refetchTasks();
    } catch (err) {
      setError(err instanceof Error ? err.message : "停止执行失败");
    } finally {
      setStopping(false);
    }
  };

  if (detailLoading && !group) {
    return (
      <div className="grid flex-1 place-items-center text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
      </div>
    );
  }

  if (detailErrObj && !group) {
    const rawMsg = detailErrObj instanceof Error ? detailErrObj.message : "无法加载群聊";
    const isForbidden = /\b403\b|forbidden|permission|not a member|权限/i.test(rawMsg);
    return (
      <div
        role="alert"
        data-testid="group-detail-error"
        className="flex flex-1 flex-col items-center justify-center px-6 text-center"
      >
        <Users className="size-8 text-muted-foreground/50" />
        <p className="mt-3 text-sm font-medium text-foreground">
          {isForbidden ? "你没有权限访问此群聊" : "群聊不存在或加载失败"}
        </p>
        <p className="mt-1 max-w-md text-xs text-muted-foreground">{rawMsg}</p>
        <div className="mt-4 flex items-center gap-2">
          {onBackToGroups && (
            <button
              type="button"
              onClick={onBackToGroups}
              className="rounded-full bg-neutral-900 px-4 py-1.5 text-xs font-medium text-white hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
            >
              返回群聊列表
            </button>
          )}
          {!isForbidden && (
            <button
              type="button"
              onClick={() => void refetchDetail()}
              className="rounded-full border border-border bg-background px-3.5 py-1.5 text-xs text-foreground hover:bg-muted"
            >
              重试
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <section
      data-testid="group-chat-view"
      data-chat-mode="multi"
      className="relative flex min-h-0 flex-1 overflow-hidden"
    >
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">

      <div
        data-testid="group-floating-header"
        className={
          compactHeader
            ? "pointer-events-none absolute inset-x-0 top-0 z-20 flex items-center justify-between px-3 py-1.5"
            : "pointer-events-none absolute inset-x-0 top-0 z-20 flex items-start px-3 pt-3 pb-1.5 sm:px-6"
        }
      >
        {!compactHeader && onBackToGroups && (
          <div className="pointer-events-auto absolute top-3 left-3 sm:left-6">
            <button
              type="button"
              onClick={onBackToGroups}
              aria-label="返回全部群聊"
              data-testid="group-back-to-list"
              className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <ArrowLeft className="size-3.5" />
              <span>群聊</span>
            </button>
          </div>
        )}

        {compactHeader ? (
          <button
            type="button"
            onClick={() => setActivityPanelOpen((cur) => !cur)}
            aria-expanded={activityPanelOpen}
            aria-label={`查看「${group?.name ?? "群组"}」活动汇总`}
            data-testid="group-title-activity-trigger"
            data-group-activity-trigger
            className="pointer-events-auto inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border/70 bg-background/85 px-2.5 py-1 text-[11.5px] font-medium text-foreground shadow-2xs backdrop-blur-sm transition-colors hover:bg-background"
          >
            {runningAgentCount > 0 && (
              <span className="size-1.5 shrink-0 rounded-full bg-sky-500" aria-hidden="true" />
            )}
            <span>群组活动</span>
            <ChevronRight
              className={`size-3.5 shrink-0 text-muted-foreground transition-transform duration-150 ${
                activityPanelOpen ? "rotate-90" : ""
              }`}
            />
          </button>
        ) : (
        <div className="mx-auto flex w-full max-w-[1000px] justify-center">
          <button
            type="button"
            onClick={() => setActivityPanelOpen((cur) => !cur)}
            aria-expanded={activityPanelOpen}
            aria-label={`查看「${group?.name ?? "群组"}」活动汇总`}
            data-testid="group-title-activity-trigger"
            data-group-activity-trigger
            className="pointer-events-auto group/gtitle flex cursor-pointer flex-col items-center gap-1.5 bg-transparent p-0 text-foreground transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-offset-2 focus-visible:ring-offset-transparent"
          >
            <img
              src="/group-dot-avatar.png"
              alt=""
              aria-hidden="true"
              className="size-12 object-contain select-none sm:size-[68px]"
            />
            <span className="relative inline-flex items-center justify-center text-sm font-medium leading-tight tracking-tight text-foreground sm:text-[15px]">
              <span className="max-w-[140px] truncate text-center sm:max-w-[220px]">{group?.name ?? "群组"}</span>
              <span className="absolute left-full ml-0.5 inline-flex items-center gap-1">
                {runningAgentCount > 0 && (
                  <span className="size-1.5 shrink-0 rounded-full bg-sky-500" aria-hidden="true" />
                )}
                <ChevronRight
                  className={`size-4 shrink-0 text-muted-foreground/60 transition-transform duration-150 group-hover/gtitle:text-muted-foreground ${
                    activityPanelOpen ? "rotate-90" : ""
                  }`}
                />
              </span>
            </span>
          </button>
        </div>
        )}

        <div
          className={
            compactHeader
              ? "pointer-events-auto flex items-center"
              : "pointer-events-auto absolute top-2.5 right-3 flex items-center sm:right-5"
          }
        >
          <button
            type="button"
            onClick={onOpenDrawer}
            aria-label="群组成员"
            title="成员与配置"
            data-testid="group-members-trigger"
            className="flex cursor-pointer items-center -space-x-1.5 rounded-full p-1 transition-colors hover:bg-black/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 dark:hover:bg-white/[0.08]"
          >
            {agents.slice(0, 3).map((a) => {
              const tone = getAgentAvatarTone(a.agent_id, agentToneMap);
              return (
                <span
                  key={a.agent_id}
                  title={`Agent · ${a.name}`}
                  data-agent-tone={tone.id}
                  className={`flex size-7 items-center justify-center rounded-full border-2 border-[#ebebeb] dark:border-neutral-900 ${tone.avatarClass}`}
                >
                  <Bot className="size-3.5" />
                </span>
              );
            })}
            {members.slice(0, 3).map((m) => (
              <UserAvatar
                key={m.principal_id}
                name={m.display_name || m.email}
                principalId={m.principal_id}
                currentUserPrincipalId={session.principalId}
                size="sm"
                className="border-2 border-[#ebebeb] dark:border-neutral-900"
              />
            ))}
          </button>
        </div>
      </div>

      <div
        data-testid="group-scroll-fade-mask"
        className="min-h-0 flex-1 overflow-hidden"
        style={{
          WebkitMaskImage: compactHeader
            ? "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.22) 24px, #000 48px)"
            : "linear-gradient(to bottom, transparent 0px, transparent 56px, rgba(0, 0, 0, 0.22) 86px, #000 132px)",
          maskImage: compactHeader
            ? "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.22) 24px, #000 48px)"
            : "linear-gradient(to bottom, transparent 0px, transparent 56px, rgba(0, 0, 0, 0.22) 86px, #000 132px)",
        }}
      >
      <div
        ref={scrollContainerRef}
        onScroll={handleTimelineScroll}
        className={`dap-chat-selectable size-full overflow-x-hidden overflow-y-auto px-3 pb-10 sm:px-5 ${
          compactHeader ? "pt-12" : "pt-[128px] sm:px-6 pb-12"
        }`}
        aria-label="群组消息"
      >
        <GroupTimeline
          session={session} groupId={groupId} detail={detail} queryKey={queryKey} messages={messages}
          messagesLoading={messagesLoading} agentToneMap={agentToneMap}
          onOpenResource={onOpenResource} canSplit={canSplit} onOpenManagedSession={onOpenManagedSession}
          selectedBlock={selectedBlock} selectBlock={selectBlock}
          msgRefs={msgRefs} scrollContainerRef={scrollContainerRef}
          highlightedNodeId={highlightState?.nodeId ?? null}
          highlightSeq={highlightState?.seq ?? 0}
          onReply={handleStartReply} onMention={handleMentionSender} onSelectCitation={onSelectCitation}
          handleJumpToMessage={handleJumpToMessage} setError={setError} onOpenDrawer={onOpenDrawer}
        />
      </div>
      <ChatSelectionToolbar
        containerRef={scrollContainerRef}
        onComment={handleOpenQuoteComment}
        disabled={Boolean(group?.archived)}
      />
      </div>

      <div className="shrink-0 px-3 pt-1 pb-3 sm:px-6">
        <div className="relative mx-auto w-full max-w-[1000px]">

          <ScrollToBottomButton
            visible={!isExecuting && (isAwayFromBottom || hasUnreadNewMessages)}
            hasUnread={hasUnreadNewMessages}
            onClick={() => scrollToLatest("smooth")}
          />

          <div
            className={`pointer-events-none absolute bottom-full left-1/2 z-20 mb-2.5 -translate-x-1/2 transition-all duration-200 ${
              showExecutionStatus
                ? "translate-y-0 scale-100 opacity-100"
                : "translate-y-1 scale-95 opacity-0"
            }`}
          >
            {showExecutionStatus && (
              <button
                type="button"
                data-testid="group-status-bubble"
                onClick={() => scrollToLatest("smooth")}
                className="pointer-events-auto inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-black/[0.08] bg-white/95 px-3 py-1 text-xs font-medium text-foreground shadow-md backdrop-blur-md transition-transform hover:scale-[1.02] active:scale-95 dark:border-white/[0.1] dark:bg-[#2c2c2e]/95 dark:text-neutral-100"
              >
                <Loader2 className="size-3.5 animate-spin text-sky-500" />
                <span>
                  {runningAgentCount > 1 ? `${runningAgentCount} 个 Agent 执行中` : "执行中"}
                </span>
              </button>
            )}
          </div>

          {mentionQuery !== null && mentionCandidates.length > 0 && (
            <div
              data-testid="group-mention-popover"
              className="absolute bottom-full left-0 z-30 mb-2 max-h-52 w-72 overflow-y-auto rounded-2xl border border-border bg-popover p-1 shadow-lg"
            >
              {mentionCandidates.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => insertMention(item.name)}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs hover:bg-muted"
                >
                  {item.kind === "agent" ? (
                    <span
                      className={`flex size-6 shrink-0 items-center justify-center rounded-full ${getAgentAvatarTone(item.id, agentToneMap).avatarClass}`}
                    >
                      <Bot className="size-3.5" />
                    </span>
                  ) : (
                    <UserAvatar
                      name={item.name}
                      principalId={item.id}
                      currentUserPrincipalId={session.principalId}
                      size="xs"
                    />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-foreground">{item.name}</div>
                    <div className="truncate text-[10px] text-muted-foreground">{item.subtitle}</div>
                  </div>
                </button>
              ))}
            </div>
          )}

          {plusMenuOpen && (
            <div
              role="menu"
              aria-label="添加附件或扩展功能"
              data-testid="group-plus-menu"
              data-group-floating-popover
              className="animate-in fade-in-0 zoom-in-95 duration-150 absolute bottom-full left-0 z-30 mb-2 w-48 rounded-2xl border border-border bg-popover p-1.5 text-xs text-popover-foreground shadow-lg"
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setPlusMenuOpen(false);
                  fileInputRef.current?.click();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-muted"
              >
                <Paperclip className="size-4 text-muted-foreground" />
                <span>上传图片 / 音视频 / 文件</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setPlusMenuOpen(false);
                  handleInputChange(`${input}${input && !input.endsWith(" ") ? " " : ""}@`);
                  inputRef.current?.focus();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-muted"
              >
                <AtSign className="size-4 text-muted-foreground" />
                <span>提及成员或 Agent</span>
              </button>
            </div>
          )}

          {attachedFiles.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5 px-1">
              {attachedFiles.map((f) => (
                <span
                  key={f.file_id}
                  className="inline-flex items-center gap-1 rounded-full bg-white/90 px-2.5 py-1 text-xs text-foreground shadow-2xs dark:bg-[#2c2c2e]"
                >
                  <Paperclip className="size-3 text-muted-foreground" />
                  <span className="max-w-[180px] truncate">{f.filename}</span>
                  <button
                    type="button"
                    aria-label={`移除 ${f.filename}`}
                    onClick={() => composer.edit({ attachedFiles: attachedFiles.filter(x => x.file_id !== f.file_id) })}
                    className="rounded-full p-0.5 text-muted-foreground hover:text-foreground"
                  >
                    <X className="size-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              <span>{error}</span>
              {errorIsModelMissing && onOpenModelSettings && (
                <button
                  type="button"
                  onClick={onOpenModelSettings}
                  className="shrink-0 rounded-full bg-foreground px-2.5 py-1 text-[11px] font-medium text-background transition-opacity hover:opacity-90"
                >
                  前往配置模型
                </button>
              )}
            </div>
          )}

          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(e) => {
              void handleUploadFiles(e.target.files);
              e.target.value = "";
            }}
          />

          {(() => {
            const composerExpanded =
              composerFocused ||
              plusMenuOpen ||
              Boolean(replyTo) ||
              input.trim().length > 0 ||
              attachedFiles.length > 0 ||
              isExecuting;
            const replyTone = replyTo
              ? getAgentAvatarTone(replyTo.sender_id || replyTo.sender_name, agentToneMap)
              : null;
            return (
              <form
                ref={composerRef}
                onSubmit={(e) => void handleSend(e)}
                data-testid="group-pill-composer"
                data-expanded={composerExpanded ? "true" : "false"}
                onClick={(event) => {
                  if (!composerExpanded) {
                    setComposerFocused(true);
                    if (!(event.target as HTMLElement | null)?.closest("button, [role='menu']")) {
                      inputRef.current?.focus();
                    }
                  }
                }}
                onFocusCapture={() => setComposerFocused(true)}
                className={`relative flex w-full flex-wrap items-center rounded-[28px] border border-black/[0.08] bg-white shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition-all duration-200 focus-within:border-black/[0.18] dark:border-white/[0.1] dark:bg-[#2a2a2d] dark:shadow-[0_1px_2px_rgba(0,0,0,0.35),0_12px_28px_-14px_rgba(0,0,0,0.65)] dark:focus-within:border-white/[0.2] ${
                  composerExpanded ? "gap-x-1.5" : "min-h-[50px] cursor-text gap-1.5 py-1.5 pr-2 pl-2.5"
                }`}
              >
                <GroupComposerReplyBar
                  replyTo={replyTo}
                  tone={replyTone}
                  onJump={handleJumpToMessage}
                  onCancel={() => composer.edit({ replyId: null })}
                />

                <div
                  className={`group/gplus relative flex shrink-0 items-center ${
                    composerExpanded ? "order-2 pt-2.5 pb-2.5 pl-3" : "order-1"
                  }`}
                >
                  <button
                    type="button"
                    title="添加附件或提及"
                    aria-label="添加附件或扩展功能"
                    aria-expanded={plusMenuOpen}
                    data-group-floating-popover
                    onClick={() => {
                      setComposerFocused(true);
                      setPlusMenuOpen((v) => !v);
                    }}
                    className="inline-flex size-8 cursor-pointer items-center justify-center bg-transparent text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none"
                  >
                    {uploading ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-5" strokeWidth={1.75} />}
                  </button>
                  {!plusMenuOpen && (
                    <span
                      role="tooltip"
                      className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1.5 -translate-x-1/2 whitespace-nowrap rounded-lg bg-popover px-2 py-1 text-[11px] text-popover-foreground opacity-0 shadow-md ring-1 ring-border/80 transition-opacity duration-150 group-hover/gplus:opacity-100"
                    >
                      添加附件或提及
                    </span>
                  )}
                </div>

                <div
                  className={
                    composerExpanded
                      ? `order-1 w-full px-4 ${replyTo ? "pt-2.5" : "pt-3.5"}`
                      : "order-2 flex min-w-0 flex-1 items-center py-1"
                  }
                >
                  <textarea
                    ref={inputRef}
                    rows={1}
                    value={input}
                    onChange={(e) => handleInputChange(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                      if (e.key === "Escape" && mentionQuery === null && replyTo) {
                        e.preventDefault();
                        composer.edit({ replyId: null });
                        return;
                      }
                      if (e.key === "Enter" && !e.shiftKey) {
                        if (mentionQuery !== null && mentionCandidates.length > 0) {
                          e.preventDefault();
                          insertMention(mentionCandidates[0].name);
                          return;
                        }
                        e.preventDefault();
                        void handleSend();
                      }
                    }}
                    placeholder={replyTo ? "回复消息…" : "发送群组消息，输入 @ 提及成员或 Agent…"}
                    className="block max-h-36 min-h-6 w-full resize-none bg-transparent text-base leading-6 text-foreground outline-none placeholder:text-[#868593] sm:text-[15px]"
                  />
                </div>

                {composerExpanded && <div className="order-3 flex min-w-0 flex-1 items-center gap-1 pt-2.5 pb-2.5" />}

                <div
                  className={`flex shrink-0 items-center gap-1.5 ${
                    composerExpanded ? "order-4 pt-2.5 pr-3 pb-2.5" : "order-3"
                  }`}
                >
                  <VoiceRecorderButton
                    onRecorded={(file) => {
                      const dt = typeof DataTransfer !== "undefined" ? new DataTransfer() : null;
                      if (dt) {
                        dt.items.add(file);
                        void handleUploadFiles(dt.files);
                      } else {
                        void uploadLibraryFile(session, file)
                          .then((uploaded) => composer.edit({ attachedFiles: [...composer.store.getState().draft.attachedFiles, uploaded] }))
                          .catch(() => setError("语音上传失败，请重试"));
                      }
                    }}
                  />

                  {isExecuting ? (
                    <>
                      {(input.trim().length > 0 || attachedFiles.length > 0) && (
                        <button
                          type="submit"
                          aria-label="追加发送消息"
                          title="追加发送消息"
                          className="flex size-9 cursor-pointer items-center justify-center rounded-full bg-neutral-900 text-white transition-opacity hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
                        >
                          <ArrowUp className="size-4" strokeWidth={2} />
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={stopping}
                        onClick={() => void handleStopTasks()}
                        aria-label="停止执行"
                        title="停止执行"
                        data-testid="group-stop-button"
                        className="flex size-9 cursor-pointer items-center justify-center rounded-full bg-[#2563eb] text-white transition-opacity hover:opacity-90 disabled:opacity-50"
                      >
                        <Square className="size-3 fill-current" />
                      </button>
                    </>
                  ) : (
                    <button
                      type="submit"
                      disabled={!input.trim() && attachedFiles.length === 0}
                      aria-label="发送群组消息"
                      title="发送"
                      className="flex size-9 cursor-pointer items-center justify-center rounded-full bg-neutral-900 text-white transition-opacity hover:opacity-90 disabled:opacity-30 dark:bg-neutral-100 dark:text-neutral-900"
                    >
                      <ArrowUp className="size-4" strokeWidth={2} />
                    </button>
                  )}
                </div>
              </form>
            );
          })()}
        </div>
      </div>
      </div>

      {activityPanelOpen && (
        <div className="pointer-events-none absolute top-24 right-3 z-30 flex max-w-[calc(100%-1.5rem)] items-start sm:top-14 sm:right-4">
          <div className="pointer-events-auto max-w-full">
            <GroupActivityPanel
              session={session}
              groupId={groupId}
              tasks={tasks}
              managedSessions={managedSessions}
              hasMore={hasMoreTasks}
              loadingMore={loadingMoreTasks}
              onLoadMore={() => void handleLoadMoreTasks()}
              agents={agents}
              messages={messages}
              agentToneMap={agentToneMap}
              onJumpToMessage={(nodeId) => {
                setActivityPanelOpen(false);
                handleJumpToMessage(nodeId);
              }}
              onReplyToMessage={(msg) => {
                setActivityPanelOpen(false);
                handleStartReply(msg);
              }}
              onInspectRun={onInspectRun}
              onOpenManagedSession={
                onOpenManagedSession
                  ? (cid, bid) => {
                      setActivityPanelOpen(false);
                      onOpenManagedSession(cid, bid);
                    }
                  : undefined
              }
            />
          </div>
        </div>
      )}
    </section>
  );
}
