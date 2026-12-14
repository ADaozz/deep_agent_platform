"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowUp,
  AtSign,
  Bot,
  Check,
  ChevronRight,
  Copy,
  Ellipsis,
  Loader2,
  Paperclip,
  Plus,
  Reply,
  SmilePlus,
  Square,
  Users,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import {
  ImageAttachment,
  VideoAttachment,
  isImageAttachment,
  isVideoAttachment,
} from "@/components/chat/MediaAttachment";
import { VoiceAttachment, isAudioAttachment } from "@/components/chat/VoiceAttachment";
import { VoiceRecorderButton } from "@/components/chat/VoiceRecorderButton";
import type { CitationRef } from "@/components/citation/types";
import { ScrollToBottomButton } from "@/components/ui/scroll-to-bottom-button";
import { UserAvatar } from "@/components/ui/user-avatar";
import { VoiceNoteGroup } from "@/components/ui/voice-note";
import {
  type AgentAvatarTone,
  buildParticipantToneMap,
  getAgentAvatarTone,
} from "@/features/groups/agentAvatar";
import {
  ACTIVE_TASK_STATUSES,
  GroupActivityPanel,
} from "@/features/groups/GroupActivityPanel";
import {
  type AuthSession,
  type GroupAgentItem,
  type GroupMemberItem,
  type GroupMessageItem,
  type GroupReactionSummary,
  type GroupTaskItem,
  type LibraryFile,
  groupsApi,
  subscribeGroupEvents,
  uploadLibraryFile,
} from "@/lib/api";

const QUICK_EMOJIS = ["❤️", "👍", "👎", "‼️", "😂", "✅"] as const;
const MORE_EMOJIS = ["🔥", "🎉", "🚀", "💡", "🙏", "👏", "👀", "🤔", "😮", "😅", "💯", "✨"] as const;
const MAX_VISIBLE_REACTIONS = 3;
const MENTION_SPLIT_RE = /(@[A-Za-z0-9_\u4e00-\u9fff-]+)/g;
const ALL_MENTION_ALIASES = new Set(["全体", "所有人", "all", "everyone", "channel"]);
const TEAM_MENTION_ALIASES = new Set(["团队", "team", "群组"]);

type MentionSemanticKind = "member" | "team" | "all";

function classifyMentionKind(
  rawName: string,
  agents: readonly GroupAgentItem[],
  members: readonly GroupMemberItem[],
  groupName?: string,
): MentionSemanticKind {
  const key = rawName.trim().toLowerCase();
  if (ALL_MENTION_ALIASES.has(key)) return "all";
  const isAgent = agents.some(
    (a) => a.name.toLowerCase() === key || a.name.replace(/\s+/g, "").toLowerCase() === key,
  );
  if (isAgent) return "member";
  const isMember = members.some(
    (m) =>
      (m.display_name || "").replace(/\s+/g, "").toLowerCase() === key ||
      (m.email || "").split("@")[0].toLowerCase() === key,
  );
  if (isMember) return "member";
  if (TEAM_MENTION_ALIASES.has(key) || (groupName && groupName.replace(/\s+/g, "").toLowerCase() === key)) {
    return "team";
  }
  return "team";
}

function getMentionClassName(
  kind: MentionSemanticKind,
  onSkyBubble: boolean,
  memberTone?: AgentAvatarTone | null,
): string {
  if (onSkyBubble) {
    switch (kind) {
      case "all":
        return "inline cursor-pointer font-semibold text-[#fef08a] transition-opacity hover:underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-white/70";
      case "team":
        return "inline cursor-pointer font-semibold text-[#bbf7d0] transition-opacity hover:underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-white/70";
      case "member":
      default:
        return "inline cursor-pointer font-semibold text-[#e0f2fe] underline decoration-white/45 underline-offset-2 transition-opacity hover:decoration-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-white/70";
    }
  }
  switch (kind) {
    case "all":
      return "inline cursor-pointer font-semibold text-amber-600/90 transition-colors hover:underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400/60 dark:text-amber-300/90";
    case "team":
      return "inline cursor-pointer font-semibold text-emerald-600/90 transition-colors hover:underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-emerald-400/60 dark:text-emerald-300/90";
    case "member":
    default:
      return `inline cursor-pointer font-semibold transition-colors hover:underline underline-offset-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring/50 ${
        memberTone ? memberTone.mentionClass : "text-sky-600/90 dark:text-sky-300/90"
      }`;
  }
}

function renderTextWithMentions(
  content: string,
  options: {
    onSkyBubble: boolean;
    agents: readonly GroupAgentItem[];
    members: readonly GroupMemberItem[];
    toneMap: ReadonlyMap<string, AgentAvatarTone>;
    groupName?: string;
    onSelectMention: (name: string) => void;
  },
): React.ReactNode {
  const parts = content.split(MENTION_SPLIT_RE);
  if (parts.length === 1) return content;
  return parts.map((part, idx) => {
    if (part.startsWith("@") && part.length > 1) {
      const targetName = part.slice(1);
      const kind = classifyMentionKind(targetName, options.agents, options.members, options.groupName);
      const memberTone =
        kind === "member" ? getAgentAvatarTone(targetName.replace(/\s+/g, "").toLowerCase(), options.toneMap) : null;
      return (
        <button
          key={`mention-${idx}-${targetName}`}
          type="button"
          data-mention={targetName}
          data-mention-kind={kind}
          data-mention-tone={memberTone?.id}
          onClick={(e) => {
            e.stopPropagation();
            options.onSelectMention(targetName);
          }}
          className={getMentionClassName(kind, options.onSkyBubble, memberTone)}
        >
          {part}
        </button>
      );
    }
    return <React.Fragment key={`text-${idx}`}>{part}</React.Fragment>;
  });
}

function formatShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatDividerTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function initials(name: string): string {
  const clean = (name || "?").trim();
  return clean.slice(0, 2).toUpperCase();
}

function singleLineExcerpt(text: string, maxLen = 90): string {
  const collapsed = (text || "").replace(/\s+/g, " ").trim();
  if (!collapsed) return "（附件消息）";
  return collapsed.length > maxLen ? `${collapsed.slice(0, maxLen)}…` : collapsed;
}

function formatTaskError(raw: string): string {
  if (/model is not configured/i.test(raw)) {
    return "尚未配置可用模型，请前往「设置 → 高级与管理 → 模型服务」配置后再试。";
  }
  return `Agent 执行失败：${raw}`;
}

async function copyText(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fallback below.
    }
  }
  if (typeof document === "undefined") return false;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    document.body.removeChild(ta);
  }
}

/**
 * Dots-style Instant Messaging Group Chat View:
 * - Current user messages right-aligned; other users & persistent Agents left-aligned.
 * - Consecutive same-sender compact grouping (no duplicate avatar/name/timestamp within 3 min).
 * - Compact floating hover action bar (SmilePlus / Reply / Ellipsis) with zero layout shift.
 * - Lightweight aggregated message reactions with real-time SSE sync.
 * - Integrated quote/reply inside composer & bubble top, click to jump & highlight original message.
 */
export function GroupChatView({
  session,
  groupId,
  onOpenDrawer,
  onBackToGroups,
  onOpenModelSettings,
  onInspectRun,
  onSelectCitation,
}: {
  session: AuthSession;
  groupId: string;
  onOpenDrawer: () => void;
  onBackToGroups?: () => void;
  onOpenModelSettings?: () => void;
  onInspectRun?: (runId: string) => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
}) {
  const queryClient = useQueryClient();
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [composerFocused, setComposerFocused] = useState(false);
  const composerRef = useRef<HTMLFormElement | null>(null);
  const [activityPanelOpen, setActivityPanelOpen] = useState(false);
  const [hasUnreadNewMessages, setHasUnreadNewMessages] = useState(false);
  const [isAwayFromBottom, setIsAwayFromBottom] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorIsModelMissing, setErrorIsModelMissing] = useState(false);
  const [replyTo, setReplyTo] = useState<GroupMessageItem | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<LibraryFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);

  const [emojiPickerNodeId, setEmojiPickerNodeId] = useState<string | null>(null);
  const [emojiExpanded, setEmojiExpanded] = useState(false);
  const [emojiPickerPlacement, setEmojiPickerPlacement] = useState<"top" | "bottom">("top");
  const [moreMenuNodeId, setMoreMenuNodeId] = useState<string | null>(null);
  const [activeActionNodeId, setActiveActionNodeId] = useState<string | null>(null);
  const [copiedNodeId, setCopiedNodeId] = useState<string | null>(null);
  const [highlightedNodeId, setHighlightedNodeId] = useState<string | null>(null);
  const [inspectedReactionKey, setInspectedReactionKey] = useState<string | null>(null);
  const [expandedReactionsNodeId, setExpandedReactionsNodeId] = useState<string | null>(null);
  const [inspectedMention, setInspectedMention] = useState<{
    nodeId: string;
    name: string;
    kind: "agent" | "user" | "team" | "all";
    subtitle: string;
    modelId?: string;
    isDefault?: boolean;
    anchor?: "header" | "mention";
  } | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const highlightTimerRef = useRef<number | undefined>(undefined);
  const msgRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const containerRef = useRef<HTMLElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const isNearBottomRef = useRef(true);
  const prevMessageCountRef = useRef<number | null>(null);
  const initialScrolledGroupRef = useRef<string | null>(null);

  const queryKey = useMemo(
    () => ["group-messages", session.tenantId, groupId] as const,
    [session.tenantId, groupId],
  );

  const tasksQueryKey = useMemo(
    () => ["group-tasks", session.tenantId, groupId] as const,
    [session.tenantId, groupId],
  );

  const {
    data: detail,
    isLoading: detailLoading,
    isError: detailError,
    error: detailErrObj,
    refetch: refetchDetail,
  } = useQuery({
    queryKey: ["group-detail", session.tenantId, groupId],
    queryFn: () => groupsApi(session).detail(groupId),
    retry: false,
  });

  const {
    data: messages = [],
    isLoading: messagesLoading,
    refetch: refetchMessages,
  } = useQuery({
    queryKey,
    queryFn: () => groupsApi(session).messages(groupId),
    refetchInterval: 4000,
  });

  const [extraTasks, setExtraTasks] = useState<GroupTaskItem[]>([]);
  const [extraHasMore, setExtraHasMore] = useState<boolean | null>(null);
  const [loadingMoreTasks, setLoadingMoreTasks] = useState(false);

  const { data: tasksPage, refetch: refetchTasks } = useQuery<{ items: GroupTaskItem[]; hasMore: boolean }>({
    queryKey: tasksQueryKey,
    queryFn: () => groupsApi(session).tasksPage(groupId, 30, 0),
    refetchInterval: 4000,
  });

  const tasks = useMemo(() => {
    const first = tasksPage?.items ?? [];
    if (extraTasks.length === 0) return first;
    const seen = new Set(first.map((t) => t.task_id));
    return [...first, ...extraTasks.filter((t) => !seen.has(t.task_id))];
  }, [tasksPage?.items, extraTasks]);

  const hasMoreTasks = extraHasMore ?? tasksPage?.hasMore ?? false;

  const handleLoadMoreTasks = useCallback(async () => {
    if (loadingMoreTasks) return;
    setLoadingMoreTasks(true);
    try {
      const historyCount = tasks.filter((t) => !ACTIVE_TASK_STATUSES.has(t.status)).length;
      const page = await groupsApi(session).tasksPage(groupId, 30, historyCount);
      setExtraTasks((prev) => {
        const seen = new Set(prev.map((t) => t.task_id));
        return [...prev, ...page.items.filter((t) => !seen.has(t.task_id))];
      });
      setExtraHasMore(page.hasMore);
    } finally {
      setLoadingMoreTasks(false);
    }
  }, [loadingMoreTasks, tasks, session, groupId]);

  // Real-time SSE subscription for messages, reactions, and agent task lifecycle/activity events.
  useEffect(() => {
    const ctrl = new AbortController();
    subscribeGroupEvents(
      session,
      groupId,
      () => {
        void refetchMessages();
        void refetchTasks();
        void queryClient.invalidateQueries({ queryKey: ["group-task-trace", session.tenantId, groupId] });
      },
      ctrl.signal,
    );
    return () => ctrl.abort();
  }, [session, groupId, refetchMessages, refetchTasks, queryClient]);

  // Reset scroll tracking & pagination when switching groups.
  useEffect(() => {
    isNearBottomRef.current = true;
    prevMessageCountRef.current = null;
    initialScrolledGroupRef.current = null;
    setIsAwayFromBottom(false);
    setHasUnreadNewMessages(false);
    setActivityPanelOpen(false);
    setExtraTasks([]);
    setExtraHasMore(null);
  }, [groupId]);

  // Auto-grow single-line composer textarea as input wraps.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  }, [input]);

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

  // Jump straight to the latest message when entering a historical group chat.
  useEffect(() => {
    if (messagesLoading || messages.length === 0) return;
    if (initialScrolledGroupRef.current === groupId) return;
    initialScrolledGroupRef.current = groupId;
    scrollToLatest("auto");
    const raf = window.requestAnimationFrame(() => {
      scrollToLatest("auto");
    });
    return () => window.cancelAnimationFrame(raf);
  }, [groupId, messagesLoading, messages.length, scrollToLatest]);

  // Track new messages arriving: auto-follow if near bottom, else mark unread without forcing scroll.
  useEffect(() => {
    const prev = prevMessageCountRef.current;
    prevMessageCountRef.current = messages.length;
    if (prev === null) return;
    if (messages.length > prev) {
      if (isNearBottomRef.current) {
        scrollToLatest("smooth");
      } else {
        setHasUnreadNewMessages(true);
      }
    }
  }, [messages.length, scrollToLatest]);

  const handleTimelineScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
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

  // Close popovers & activity panel on outside click or Escape.
  useEffect(() => {
    if (
      !emojiPickerNodeId &&
      !moreMenuNodeId &&
      !inspectedReactionKey &&
      !expandedReactionsNodeId &&
      !inspectedMention &&
      !plusMenuOpen &&
      !activityPanelOpen
    ) {
      return;
    }
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (activityPanelOpen && !target?.closest("[data-group-activity-panel], [data-group-activity-trigger]")) {
        setActivityPanelOpen(false);
      }
      if (target?.closest("[data-group-floating-popover]")) return;
      setEmojiPickerNodeId(null);
      setEmojiExpanded(false);
      setMoreMenuNodeId(null);
      setInspectedReactionKey(null);
      setExpandedReactionsNodeId(null);
      setInspectedMention(null);
      setPlusMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setEmojiPickerNodeId(null);
        setEmojiExpanded(false);
        setMoreMenuNodeId(null);
        setInspectedReactionKey(null);
        setExpandedReactionsNodeId(null);
        setInspectedMention(null);
        setPlusMenuOpen(false);
        setActivityPanelOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [
    emojiPickerNodeId,
    moreMenuNodeId,
    inspectedReactionKey,
    expandedReactionsNodeId,
    inspectedMention,
    plusMenuOpen,
    activityPanelOpen,
  ]);

  useEffect(() => () => window.clearTimeout(highlightTimerRef.current), []);

  const group = detail?.group;
  const members = detail?.members ?? [];
  const agents = detail?.agents ?? [];
  const agentToneMap = useMemo(() => buildParticipantToneMap(agents, members), [agents, members]);
  const otherHumanMembersCount = useMemo(
    () => members.filter((m) => m.principal_id !== session.principalId).length,
    [members, session.principalId],
  );
  const enabledAgentsCount = useMemo(
    () => agents.filter((a) => a.enabled).length,
    [agents],
  );
  // Identity display strategy depends on session participants, never on message speaker count.
  const isOneOnOne = Boolean(detail) && otherHumanMembersCount === 0 && enabledAgentsCount <= 1;

  const handleOpenEmojiPicker = useCallback(
    (nodeId: string, triggerEl: HTMLElement | null) => {
      setMoreMenuNodeId(null);
      setEmojiExpanded(false);
      setExpandedReactionsNodeId(null);
      if (emojiPickerNodeId === nodeId) {
        setEmojiPickerNodeId(null);
        return;
      }
      if (triggerEl && scrollContainerRef.current) {
        const triggerRect = triggerEl.getBoundingClientRect();
        const containerRect = scrollContainerRef.current.getBoundingClientRect();
        const spaceAbove = triggerRect.top - containerRect.top;
        setEmojiPickerPlacement(spaceAbove < 140 ? "bottom" : "top");
      } else {
        setEmojiPickerPlacement("top");
      }
      setEmojiPickerNodeId(nodeId);
    },
    [emojiPickerNodeId],
  );

  const mentionCandidates = useMemo(() => {
    const q = (mentionQuery ?? "").trim().toLowerCase();
    const list: Array<{ id: string; name: string; subtitle: string; kind: "agent" | "user" }> = [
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
    ];
    if (!q) return list;
    return list.filter((item) => item.name.toLowerCase().includes(q));
  }, [agents, members, mentionQuery, session.principalId]);

  const msgById = useMemo(() => new Map(messages.map((m) => [m.node_id, m])), [messages]);

  const handleInputChange = (val: string) => {
    setInput(val);
    const match = val.match(/(?:^|\s)@([^\s@]*)$/);
    setMentionQuery(match ? match[1] : null);
  };

  const insertMention = (name: string) => {
    const replaced = input.replace(/(^|\s)@([^\s@]*)$/, `$1@${name} `);
    setInput(replaced);
    setMentionQuery(null);
    inputRef.current?.focus();
  };

  const handleUploadFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    setError(null);
    try {
      const uploaded = await Promise.all(Array.from(files).map((f) => uploadLibraryFile(session, f)));
      setAttachedFiles((prev) => [...prev, ...uploaded]);
    } catch {
      setError("文件上传失败，请重试");
    } finally {
      setUploading(false);
    }
  };

  const handleJumpToMessage = useCallback((nodeId: string) => {
    const el = msgRefs.current.get(nodeId);
    if (!el) return;
    el.scrollIntoView?.({ behavior: "smooth", block: "center" });
    setHighlightedNodeId(nodeId);
    window.clearTimeout(highlightTimerRef.current);
    highlightTimerRef.current = window.setTimeout(() => {
      setHighlightedNodeId((cur) => (cur === nodeId ? null : cur));
    }, 1600);
  }, []);

  const handleToggleReaction = async (nodeId: string, emoji: string) => {
    setEmojiPickerNodeId(null);
    setEmojiExpanded(false);
    setActiveActionNodeId(null);
    try {
      const res = await groupsApi(session).reactMessage(groupId, nodeId, emoji, "toggle");
      queryClient.setQueryData<GroupMessageItem[]>(queryKey, (prev) =>
        prev
          ? prev.map((m) => (m.node_id === nodeId ? { ...m, reactions: res.reactions } : m))
          : prev,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "表情回应失败");
    }
  };

  const handleInspectMention = useCallback(
    (nodeId: string, rawName: string) => {
      const key = rawName.trim().toLowerCase();
      if (ALL_MENTION_ALIASES.has(key)) {
        setInspectedMention({
          nodeId,
          name: rawName,
          kind: "all",
          subtitle: `通知群内全部 ${members.length} 位成员与 ${agents.filter((a) => a.enabled).length} 个 Agent`,
        });
        return;
      }
      const matchedAgent = agents.find(
        (a) => a.name.toLowerCase() === key || a.name.replace(/\s+/g, "").toLowerCase() === key,
      );
      if (matchedAgent) {
        setInspectedMention({
          nodeId,
          name: matchedAgent.name,
          kind: "agent",
          subtitle: matchedAgent.role_description || "持久化协作 Agent",
          modelId: matchedAgent.model_id ?? undefined,
          isDefault: matchedAgent.is_default,
        });
        return;
      }
      const matchedMember = members.find(
        (m) =>
          (m.display_name || "").replace(/\s+/g, "").toLowerCase() === key ||
          (m.email || "").split("@")[0].toLowerCase() === key,
      );
      if (matchedMember) {
        setInspectedMention({
          nodeId,
          name: matchedMember.display_name || matchedMember.email,
          kind: "user",
          subtitle: matchedMember.email || "群组成员",
        });
        return;
      }
      setInspectedMention({
        nodeId,
        name: rawName,
        kind: "team",
        subtitle: group?.name ? `团队 · ${group.name}` : "群组团队",
      });
    },
    [agents, members, group?.name],
  );

  const handleInspectSender = useCallback(
    (msg: GroupMessageItem) => {
      const isAgentSender = msg.sender_kind === "agent" || msg.role === "assistant";
      if (isAgentSender) {
        const matchedAgent =
          agents.find((a) => a.agent_id === msg.sender_id) ??
          agents.find((a) => a.name === msg.sender_name);
        setInspectedMention((cur) =>
          cur?.nodeId === msg.node_id && cur.name === (matchedAgent?.name ?? msg.sender_name)
            ? null
            : {
                nodeId: msg.node_id,
                name: matchedAgent?.name ?? msg.sender_name,
                kind: "agent",
                subtitle: matchedAgent?.role_description || "群组协作 Agent",
                modelId: matchedAgent?.model_id ?? undefined,
                isDefault: matchedAgent?.is_default,
                anchor: "header",
              },
        );
        return;
      }
      const matchedMember =
        members.find((m) => m.principal_id === msg.sender_id) ??
        members.find((m) => m.display_name === msg.sender_name);
      setInspectedMention((cur) =>
        cur?.nodeId === msg.node_id && cur.name === (matchedMember?.display_name || msg.sender_name)
          ? null
          : {
              nodeId: msg.node_id,
              name: matchedMember?.display_name || msg.sender_name,
              kind: "user",
              subtitle: matchedMember?.email || (matchedMember?.role === "owner" ? "群主" : "群组成员"),
              anchor: "header",
            },
      );
    },
    [agents, members],
  );

  const handleMentionSender = useCallback(
    (senderName: string) => {
      const prefix = input && !input.endsWith(" ") ? `${input} ` : input;
      setInput(`${prefix}@${senderName} `);
      setMoreMenuNodeId(null);
      setEmojiPickerNodeId(null);
      setActiveActionNodeId(null);
      inputRef.current?.focus();
    },
    [input],
  );

  const handleStartReply = (msg: GroupMessageItem) => {
    setReplyTo(msg);
    setMoreMenuNodeId(null);
    setEmojiPickerNodeId(null);
    setActiveActionNodeId(null);
    inputRef.current?.focus();
  };

  const handleCopyMessage = async (msg: GroupMessageItem) => {
    const ok = await copyText(msg.content);
    setMoreMenuNodeId(null);
    if (ok) {
      setCopiedNodeId(msg.node_id);
      window.setTimeout(() => {
        setCopiedNodeId((cur) => (cur === msg.node_id ? null : cur));
      }, 1500);
    }
  };

  const handleSend = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = input.trim();
    if ((!text && attachedFiles.length === 0) || sending) return;
    const replyTarget = replyTo;
    const filesToSend = attachedFiles;
    // Clear composer immediately on submit so sent text never lingers while Agents execute.
    setInput("");
    setReplyTo(null);
    setAttachedFiles([]);
    setMentionQuery(null);
    if (inputRef.current) {
      inputRef.current.style.height = "auto";
    }
    setSending(true);
    setError(null);
    setErrorIsModelMissing(false);
    try {
      const res = await groupsApi(session).postMessage(groupId, {
        content: text,
        reply_to_node_id: replyTarget?.node_id ?? null,
        attachment_ids: filesToSend.map((f) => f.file_id),
        trigger_agents: true,
      });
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
    } finally {
      setSending(false);
    }
  };

  const activeTasks = useMemo(
    () => tasks.filter((t) => ACTIVE_TASK_STATUSES.has(t.status)),
    [tasks],
  );
  const runningAgentCount = activeTasks.length;
  const isExecuting = runningAgentCount > 0 || sending;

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

  if (detailError && !group) {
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
      ref={containerRef}
      data-testid="group-chat-view"
      data-chat-mode={isOneOnOne ? "one-on-one" : "multi"}
      className="relative flex min-h-0 flex-1 overflow-hidden"
    >
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      {/* Dot-style Floating Header Overlay (zero solid bar, crisp above the top scroll edge fade) */}
      <div
        data-testid="group-floating-header"
        className="pointer-events-none absolute inset-x-0 top-0 z-20 flex items-start px-3 pt-3 pb-1.5 sm:px-6"
      >
        {onBackToGroups && (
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
        {/* Centered Dot Avatar + Transparent Group Name & Chevron (whole region toggles Activity Panel) */}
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
              className="size-[68px] object-contain select-none"
            />
            <span className="relative inline-flex items-center justify-center text-[15px] font-medium leading-tight tracking-tight text-foreground">
              <span className="max-w-[220px] truncate text-center">{group?.name ?? "群组"}</span>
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

        {/* Top-Right Stacked Member & Agent Avatars Button (independent panel positioning) */}
        <div className="pointer-events-auto absolute top-2.5 right-3 flex items-center sm:right-5">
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

      {/* Dots-style Instant Messaging Timeline with Top Vertical Scroll Edge Fade Mask */}
      <div
        data-testid="group-scroll-fade-mask"
        className="min-h-0 flex-1 overflow-hidden"
        style={{
          WebkitMaskImage:
            "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.08) 36px, rgba(0, 0, 0, 0.6) 84px, #000 120px)",
          maskImage:
            "linear-gradient(to bottom, transparent 0px, rgba(0, 0, 0, 0.08) 36px, rgba(0, 0, 0, 0.6) 84px, #000 120px)",
        }}
      >
      <div
        ref={scrollContainerRef}
        onScroll={handleTimelineScroll}
        className="size-full overflow-x-hidden overflow-y-auto px-3 pt-[128px] pb-12 sm:px-6"
        aria-label="群组消息"
      >
        <VoiceNoteGroup>
        <div
          data-testid="group-chat-content-container"
          className="mx-auto flex w-full max-w-[1000px] flex-col"
        >
          {!messagesLoading && messages.length === 0 && (
            <div className="py-16 text-center text-sm text-muted-foreground">
              <Users className="mx-auto mb-3 size-8 opacity-40" />
              <p>在群组中直接输入消息，或使用 <code className="rounded bg-muted px-1 py-0.5 text-xs">@Agent</code> 指定成员协作。</p>
            </div>
          )}

          {messages.map((msg, idx) => {
            const isSelf = msg.sender_kind === "user" && msg.sender_id === session.principalId;
            const isAgent = msg.sender_kind === "agent" || msg.role === "assistant";
            const prev = idx > 0 ? messages[idx - 1] : null;
            const timeDiffMs = prev
              ? Math.abs(new Date(msg.created_at).getTime() - new Date(prev.created_at).getTime())
              : Infinity;
            const showTimeDivider = idx > 0 && timeDiffMs >= 600_000;
            const sameSenderRecent =
              Boolean(prev) &&
              prev!.sender_id === msg.sender_id &&
              prev!.sender_kind === msg.sender_kind &&
              !msg.reply_to_node_id &&
              timeDiffMs < 180_000;
            const quoted = msg.reply_to_node_id ? msgById.get(msg.reply_to_node_id) ?? null : null;
            const reactions: GroupReactionSummary[] = msg.reactions ?? [];
            const visibleReactions = reactions.slice(0, MAX_VISIBLE_REACTIONS);
            const overflowReactions = reactions.slice(MAX_VISIBLE_REACTIONS);
            const isPopoverOpen =
              emojiPickerNodeId === msg.node_id ||
              moreMenuNodeId === msg.node_id ||
              expandedReactionsNodeId === msg.node_id;
            const isBarForced = isPopoverOpen || activeActionNodeId === msg.node_id;
            const isHighlighted = highlightedNodeId === msg.node_id;
            const memberTone = !isSelf
              ? getAgentAvatarTone(msg.sender_id || msg.sender_name, agentToneMap)
              : null;

            return (
              <React.Fragment key={msg.node_id}>
                {showTimeDivider && (
                  <div className="my-3 flex justify-center">
                    <time
                      dateTime={msg.created_at}
                      className="text-[11px] tabular-nums text-muted-foreground/65"
                    >
                      {formatDividerTime(msg.created_at)}
                    </time>
                  </div>
                )}

                <div
                  ref={(el) => {
                    if (el) msgRefs.current.set(msg.node_id, el);
                    else msgRefs.current.delete(msg.node_id);
                  }}
                  data-testid={`group-msg-${msg.node_id}`}
                  data-sender-grouped={sameSenderRecent ? "true" : "false"}
                  data-highlighted={isHighlighted ? "true" : "false"}
                  className={`group/gmsg flex rounded-2xl transition-shadow ${
                    isOneOnOne ? "gap-0" : "gap-2"
                  } ${
                    isSelf ? "justify-end" : "justify-start"
                  } ${sameSenderRecent ? "mt-0.5" : "mt-3.5"} ${
                    isHighlighted ? "bg-sky-500/10 ring-2 ring-sky-500/50" : ""
                  }`}
                >
                  {/* Multi-party only: left compact avatar for other users & Agents (empty placeholder preserves alignment on grouped messages) */}
                  {!isSelf && !isOneOnOne && (
                    <div className="w-[26px] shrink-0 pt-0.5" data-testid={`group-msg-avatar-col-${msg.node_id}`}>
                      {!sameSenderRecent && memberTone && (
                        <button
                          type="button"
                          data-testid={`group-msg-avatar-${msg.node_id}`}
                          data-agent-tone={memberTone.id}
                          data-group-floating-popover
                          aria-label={`查看 ${msg.sender_name} 成员信息`}
                          onClick={() => handleInspectSender(msg)}
                          className={`flex size-[26px] cursor-pointer items-center justify-center rounded-full text-[11px] font-medium transition-opacity hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 ${memberTone.avatarClass}`}
                        >
                          {isAgent ? (
                            <Bot className="size-3.5" />
                          ) : msg.sender_avatar ? (
                            <img
                              src={msg.sender_avatar}
                              alt={msg.sender_name}
                              className="size-full rounded-full object-cover"
                            />
                          ) : (
                            <span>{initials(msg.sender_name)}</span>
                          )}
                        </button>
                      )}
                    </div>
                  )}

                  <div className={`flex max-w-[85%] flex-col ${isSelf ? "items-end" : "items-start"}`}>
                    {/* Multi-party only: sender name (low-saturation identity color) & weakened timestamp on first bubble of a run */}
                    {!isSelf && !isOneOnOne && !sameSenderRecent && memberTone && (
                      <div
                        data-testid={`group-msg-sender-header-${msg.node_id}`}
                        className="mb-1 flex items-center gap-1.5 px-1"
                      >
                        <button
                          type="button"
                          data-testid={`group-msg-sender-name-${msg.node_id}`}
                          data-member-tone={memberTone.id}
                          data-group-floating-popover
                          onClick={() => handleInspectSender(msg)}
                          className={`cursor-pointer text-[12.5px] font-medium leading-none transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:underline ${memberTone.nameClass}`}
                        >
                          {msg.sender_name}
                        </button>
                        {msg.proactive && (
                          <span className="text-[10px] text-muted-foreground/60">主动汇报</span>
                        )}
                        <time
                          dateTime={msg.created_at}
                          className="text-[10px] tabular-nums text-muted-foreground/45"
                        >
                          {formatShortTime(msg.created_at)}
                        </time>
                      </div>
                    )}

                    {/* Message Bubble + Corner-Attached Reactions + Lightweight Borderless Actions */}
                    <div className="relative max-w-full">
                      {/* Corner-Attached Dot-style Reaction Bubbles (zero layout shift) */}
                      {reactions.length > 0 && (
                        <div
                          data-testid={`group-reactions-${msg.node_id}`}
                          className={`absolute -top-2.5 z-10 flex items-center gap-1 ${
                            isSelf ? "right-[calc(100%-22px)]" : "right-2"
                          }`}
                        >
                          {visibleReactions.map((rx) => {
                            const reactorNames = rx.reactors
                              .map((r) => (r.kind === "agent" ? `${r.name} (Agent)` : r.name))
                              .join("、");
                            const rxKey = `${msg.node_id}:${rx.emoji}`;
                            return (
                              <div key={rx.emoji} className="group/rx relative" data-group-floating-popover>
                                <button
                                  type="button"
                                  title={reactorNames}
                                  aria-label={`${rx.emoji} ${rx.count} (${reactorNames})`}
                                  aria-pressed={rx.reacted_by_me}
                                  onClick={() => void handleToggleReaction(msg.node_id, rx.emoji)}
                                  onContextMenu={(e) => {
                                    e.preventDefault();
                                    setInspectedReactionKey((cur) => (cur === rxKey ? null : rxKey));
                                  }}
                                  className={`animate-reaction-pop inline-flex h-6 cursor-pointer items-center justify-center rounded-full text-[13px] leading-none ring-2 ring-[#ebebeb] transition-transform duration-150 hover:scale-110 active:scale-95 dark:ring-[#222224] ${
                                    rx.count > 1 ? "gap-1 px-2" : "w-6 px-0"
                                  } ${
                                    rx.reacted_by_me
                                      ? "border border-black/12 bg-neutral-200 text-neutral-950 shadow-xs dark:border-white/15 dark:bg-[#4e4e52] dark:text-white"
                                      : "bg-white text-neutral-700 shadow-xs hover:bg-neutral-50 dark:bg-[#363639] dark:text-neutral-200 dark:hover:bg-[#424246]"
                                  }`}
                                >
                                  <span>{rx.emoji}</span>
                                  {rx.count > 1 && (
                                    <span className="text-[11px] font-medium tabular-nums">{rx.count}</span>
                                  )}
                                </button>
                                {/* Hover Reactor Tooltip */}
                                <div
                                  role="tooltip"
                                  className={`pointer-events-none absolute bottom-full left-1/2 z-30 mb-1.5 -translate-x-1/2 whitespace-nowrap rounded-lg border border-border/80 bg-popover px-2.5 py-1 text-[11px] text-popover-foreground shadow-md transition-opacity duration-150 ${
                                    inspectedReactionKey === rxKey
                                      ? "opacity-100"
                                      : "opacity-0 group-hover/rx:opacity-100"
                                  }`}
                                >
                                  {reactorNames}
                                </div>
                              </div>
                            );
                          })}

                          {overflowReactions.length > 0 && (
                            <div className="relative" data-group-floating-popover>
                              <button
                                type="button"
                                aria-label={`还有 ${overflowReactions.length} 种表情回应`}
                                onClick={() =>
                                  setExpandedReactionsNodeId((cur) => (cur === msg.node_id ? null : msg.node_id))
                                }
                                className="animate-reaction-pop inline-flex h-6 cursor-pointer items-center justify-center rounded-full bg-white px-1.5 text-[11px] font-medium tabular-nums text-muted-foreground shadow-xs ring-2 ring-[#ebebeb] transition-transform duration-150 hover:scale-105 hover:text-foreground dark:bg-[#363639] dark:ring-[#222224]"
                              >
                                +{overflowReactions.length}
                              </button>
                              {expandedReactionsNodeId === msg.node_id && (
                                <div
                                  role="dialog"
                                  aria-label="更多表情回应"
                                  data-group-floating-popover
                                  className={`absolute bottom-full z-30 mb-1.5 flex items-center gap-1 rounded-full border border-black/[0.08] bg-white/95 px-2 py-1 shadow-lg backdrop-blur-md dark:border-white/[0.1] dark:bg-[#2c2c2e]/95 ${
                                    isSelf ? "left-0" : "right-0"
                                  }`}
                                >
                                  {overflowReactions.map((rx) => {
                                    const reactorNames = rx.reactors
                                      .map((r) => (r.kind === "agent" ? `${r.name} (Agent)` : r.name))
                                      .join("、");
                                    return (
                                      <button
                                        key={rx.emoji}
                                        type="button"
                                        title={reactorNames}
                                        aria-label={`${rx.emoji} ${rx.count} (${reactorNames})`}
                                        aria-pressed={rx.reacted_by_me}
                                        onClick={() => void handleToggleReaction(msg.node_id, rx.emoji)}
                                        className={`inline-flex h-6 cursor-pointer items-center gap-1 rounded-full px-1.5 text-xs transition-transform hover:scale-110 ${
                                          rx.reacted_by_me
                                            ? "bg-neutral-200 text-neutral-950 dark:bg-[#4e4e52] dark:text-white"
                                            : "text-neutral-700 hover:bg-black/[0.05] dark:text-neutral-200 dark:hover:bg-white/[0.08]"
                                        }`}
                                      >
                                        <span>{rx.emoji}</span>
                                        {rx.count > 1 && <span className="text-[11px] tabular-nums">{rx.count}</span>}
                                      </button>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      )}

                      {/* Lightweight Borderless Outside Actions (hover / focus only) */}
                      <div
                        data-testid={`group-msg-actions-${msg.node_id}`}
                        data-group-floating-popover
                        className={`absolute top-1/2 z-20 flex -translate-y-1/2 items-center gap-1 transition-opacity duration-150 ${
                          isSelf ? "right-full mr-2" : "left-full ml-2"
                        } ${
                          isBarForced
                            ? "pointer-events-auto opacity-100"
                            : "pointer-events-none opacity-0 group-hover/gmsg:pointer-events-auto group-hover/gmsg:opacity-100 group-focus-within/gmsg:pointer-events-auto group-focus-within/gmsg:opacity-100"
                        }`}
                      >
                        <button
                          type="button"
                          title="表情回应"
                          aria-label="表情回应"
                          aria-expanded={emojiPickerNodeId === msg.node_id}
                          onClick={(e) => handleOpenEmojiPicker(msg.node_id, e.currentTarget)}
                          className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                        >
                          <SmilePlus className="size-4" strokeWidth={1.6} />
                        </button>
                        <button
                          type="button"
                          title="引用回复"
                          aria-label="引用回复"
                          onClick={() => handleStartReply(msg)}
                          className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                        >
                          <Reply className="size-4" strokeWidth={1.6} />
                        </button>

                        {/* Permission-differentiated trailing action:
                            Self messages get a direct lightweight Copy icon;
                            Agent / other user messages get More menu (Copy + @Mention). */}
                        {isSelf ? (
                          <button
                            type="button"
                            title={copiedNodeId === msg.node_id ? "已复制" : "复制消息"}
                            aria-label="复制消息"
                            onClick={() => void handleCopyMessage(msg)}
                            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                          >
                            {copiedNodeId === msg.node_id ? (
                              <Check className="size-3.5 text-emerald-500" strokeWidth={1.8} />
                            ) : (
                              <Copy className="size-3.5" strokeWidth={1.6} />
                            )}
                          </button>
                        ) : (
                          <button
                            type="button"
                            title="更多操作"
                            aria-label="更多操作"
                            aria-expanded={moreMenuNodeId === msg.node_id}
                            onClick={() => {
                              setEmojiPickerNodeId(null);
                              setEmojiExpanded(false);
                              setMoreMenuNodeId((cur) => (cur === msg.node_id ? null : msg.node_id));
                            }}
                            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                          >
                            <Ellipsis className="size-4" strokeWidth={1.6} />
                          </button>
                        )}

                        {/* Dot-style Floating Capsule Quick Emoji Picker */}
                        {emojiPickerNodeId === msg.node_id && (
                          <div
                            role="dialog"
                            aria-label="选择表情回应"
                            data-testid="group-emoji-picker"
                            data-placement={emojiPickerPlacement}
                            data-group-floating-popover
                            className={`absolute z-30 flex flex-col gap-1.5 ${
                              emojiPickerPlacement === "top" ? "bottom-full mb-2" : "top-full mt-2"
                            } ${isSelf ? "right-0 items-end" : "left-0 items-start"}`}
                          >
                            <div className="flex items-center gap-1 rounded-full border border-black/[0.08] bg-white/95 px-2 py-1 shadow-lg backdrop-blur-md dark:border-white/[0.1] dark:bg-[#2c2c2e]/95">
                              {QUICK_EMOJIS.map((emoji) => (
                                <button
                                  key={emoji}
                                  type="button"
                                  aria-label={`回应 ${emoji}`}
                                  onClick={() => void handleToggleReaction(msg.node_id, emoji)}
                                  className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-[18px] leading-none transition-transform duration-150 hover:scale-125 active:scale-95"
                                >
                                  {emoji}
                                </button>
                              ))}
                              <button
                                type="button"
                                title={emojiExpanded ? "收起更多表情" : "更多表情"}
                                aria-label="更多表情"
                                aria-expanded={emojiExpanded}
                                onClick={() => setEmojiExpanded((prev) => !prev)}
                                className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-black/[0.06] hover:text-foreground dark:hover:bg-white/[0.08]"
                              >
                                <SmilePlus className="size-4" strokeWidth={1.7} />
                              </button>
                            </div>
                            {emojiExpanded && (
                              <div
                                data-testid="group-emoji-panel"
                                className="grid grid-cols-6 gap-1 rounded-2xl border border-black/[0.08] bg-white/95 p-2 shadow-lg backdrop-blur-md dark:border-white/[0.1] dark:bg-[#2c2c2e]/95"
                              >
                                {MORE_EMOJIS.map((emoji) => (
                                  <button
                                    key={emoji}
                                    type="button"
                                    aria-label={`回应 ${emoji}`}
                                    onClick={() => void handleToggleReaction(msg.node_id, emoji)}
                                    className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-[18px] leading-none transition-transform duration-150 hover:scale-125 hover:bg-black/[0.05] active:scale-95 dark:hover:bg-white/[0.08]"
                                  >
                                    {emoji}
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        )}

                        {/* More Actions Popover (Agent & other members) */}
                        {!isSelf && moreMenuNodeId === msg.node_id && (
                          <div
                            role="menu"
                            aria-label="消息更多操作"
                            data-group-floating-popover
                            className="absolute bottom-full left-0 z-30 mb-1.5 min-w-32 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
                          >
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => void handleCopyMessage(msg)}
                              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                            >
                              {copiedNodeId === msg.node_id ? (
                                <Check className="size-3.5 text-emerald-500" />
                              ) : (
                                <Copy className="size-3.5 text-muted-foreground" />
                              )}
                              <span>{copiedNodeId === msg.node_id ? "已复制" : "复制消息"}</span>
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => handleMentionSender(msg.sender_name)}
                              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                            >
                              <AtSign className="size-3.5 text-muted-foreground" />
                              <span>{isAgent ? "提及此 Agent" : "提及此成员"}</span>
                            </button>
                          </div>
                        )}
                      </div>

                      {/* Dot-style Message Bubble (or Rare UI VoiceNote / Image / Video media bubble) */}
                      {(() => {
                        const imageAttachments = msg.attachments.filter((att) => isImageAttachment(att));
                        const videoAttachments = msg.attachments.filter((att) => !isImageAttachment(att) && isVideoAttachment(att));
                        const audioAttachments = msg.attachments.filter(
                          (att) => !isImageAttachment(att) && !isVideoAttachment(att) && isAudioAttachment(att),
                        );
                        const otherAttachments = msg.attachments.filter(
                          (att) => !isImageAttachment(att) && !isVideoAttachment(att) && !isAudioAttachment(att),
                        );
                        const hasText = msg.content.trim().length > 0;
                        const hasMedia =
                          imageAttachments.length > 0 || videoAttachments.length > 0 || audioAttachments.length > 0;
                        const isPureMedia =
                          !isAgent &&
                          hasMedia &&
                          !hasText &&
                          otherAttachments.length === 0 &&
                          !quoted;

                        if (isPureMedia) {
                          return (
                            <div
                              data-testid={`group-bubble-${msg.node_id}`}
                              data-voice-bubble={audioAttachments.length > 0 ? "true" : undefined}
                              data-media-bubble="true"
                              onClick={(e) => {
                                if ((e.target as HTMLElement).closest("button, a, video, [role='slider']")) return;
                                setActiveActionNodeId((cur) => (cur === msg.node_id ? null : msg.node_id));
                              }}
                              className={`flex flex-col gap-1.5 ${isSelf ? "items-end" : "items-start"}`}
                            >
                              {imageAttachments.map((att) => (
                                <ImageAttachment key={att.file_id} session={session} attachment={att} />
                              ))}
                              {videoAttachments.map((att) => (
                                <VideoAttachment key={att.file_id} session={session} attachment={att} />
                              ))}
                              {audioAttachments.map((att) => (
                                <VoiceAttachment
                                  key={att.file_id}
                                  session={session}
                                  attachment={att}
                                  size="md"
                                  accent={isSelf ? "#129bf2" : undefined}
                                />
                              ))}
                            </div>
                          );
                        }

                        return (
                          <div
                            data-testid={`group-bubble-${msg.node_id}`}
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest("button, a, video, [role='slider']")) return;
                              setActiveActionNodeId((cur) => (cur === msg.node_id ? null : msg.node_id));
                            }}
                            className={`rounded-[20px] px-4 py-2 text-sm leading-relaxed ${
                              isSelf
                                ? "bg-[#129bf2] text-white dark:bg-[#0ea5e9] dark:text-white"
                                : "bg-[#f6f6f7] text-neutral-900 dark:bg-[#2c2c2e] dark:text-neutral-100"
                            }`}
                          >
                            {/* Compact Inline Quote Block inside Bubble Top */}
                            {quoted && (
                              <button
                                type="button"
                                data-testid={`group-quote-${msg.node_id}`}
                                onClick={() => handleJumpToMessage(quoted.node_id)}
                                className={`mb-2 flex w-full max-w-full cursor-pointer flex-col items-start rounded-xl border-l-2 px-2.5 py-1 text-left transition-colors ${
                                  isSelf
                                    ? "border-white/70 bg-white/15 text-white/90 hover:bg-white/25"
                                    : "border-neutral-400/70 bg-black/[0.04] text-muted-foreground hover:bg-black/[0.07] dark:border-neutral-500/70 dark:bg-white/[0.06] dark:hover:bg-white/[0.1]"
                                }`}
                              >
                                <span
                                  className={`truncate text-[10px] font-medium ${
                                    isSelf ? "text-white" : "text-foreground/80"
                                  }`}
                                >
                                  {quoted.sender_name}
                                </span>
                                <span className="line-clamp-1 w-full text-[11px] opacity-85">
                                  {singleLineExcerpt(quoted.content, 72)}
                                </span>
                              </button>
                            )}

                            {hasMedia && (
                              <div className={hasText ? "mb-2 flex flex-col gap-1.5" : "flex flex-col gap-1.5"}>
                                {imageAttachments.map((att) => (
                                  <ImageAttachment key={att.file_id} session={session} attachment={att} />
                                ))}
                                {videoAttachments.map((att) => (
                                  <VideoAttachment key={att.file_id} session={session} attachment={att} />
                                ))}
                                {audioAttachments.map((att) => (
                                  <VoiceAttachment
                                    key={att.file_id}
                                    session={session}
                                    attachment={att}
                                    size="sm"
                                    accent={isSelf ? "#129bf2" : undefined}
                                  />
                                ))}
                              </div>
                            )}

                            {isAgent ? (
                              <AssistantMessageContent
                                session={session}
                                runId={msg.run_id}
                                content={msg.content}
                                onSelectCitation={onSelectCitation}
                              />
                            ) : (
                              hasText && (
                                <p className="whitespace-pre-wrap break-words">
                                  {renderTextWithMentions(msg.content, {
                                    onSkyBubble: isSelf,
                                    agents,
                                    members,
                                    toneMap: agentToneMap,
                                    groupName: group?.name,
                                    onSelectMention: (name) => handleInspectMention(msg.node_id, name),
                                  })}
                                </p>
                              )
                            )}
                            {otherAttachments.length > 0 && (
                              <div className="mt-2 flex flex-wrap gap-1.5">
                                {otherAttachments.map((att) => (
                                  <span
                                    key={att.file_id}
                                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs ${
                                      isSelf
                                        ? "bg-white/15 text-white"
                                        : "bg-black/[0.06] text-foreground/90 dark:bg-white/10"
                                    }`}
                                  >
                                    <Paperclip className="size-3" />
                                    {att.filename}
                                  </span>
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })()}

                      {/* Inline @Mention Member/Team Info Popover */}
                      {inspectedMention?.nodeId === msg.node_id && (
                        <div
                          role="dialog"
                          aria-label="提及成员信息"
                          data-testid="group-mention-info-popover"
                          data-group-floating-popover
                          className={`absolute z-30 w-60 rounded-xl border border-border bg-popover p-3 text-xs text-popover-foreground shadow-lg ${
                            inspectedMention.anchor === "header" ? "top-0 left-0" : `top-full mt-1.5 ${isSelf ? "right-0" : "left-0"}`
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex min-w-0 items-center gap-1.5">
                              <span className="truncate font-medium text-foreground">{inspectedMention.name}</span>
                              {inspectedMention.kind === "agent" && (
                                <span
                                  className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                                    getAgentAvatarTone(inspectedMention.name, agentToneMap).badgeClass
                                  }`}
                                >
                                  {inspectedMention.isDefault ? "默认 Agent" : "Agent"}
                                </span>
                              )}
                              {inspectedMention.kind === "all" && (
                                <span className="shrink-0 rounded bg-amber-500/12 px-1.5 py-0.5 text-[10px] text-amber-600 dark:text-amber-400">
                                  全体
                                </span>
                              )}
                              {inspectedMention.kind === "team" && (
                                <span className="shrink-0 rounded bg-emerald-500/12 px-1.5 py-0.5 text-[10px] text-emerald-600 dark:text-emerald-400">
                                  团队
                                </span>
                              )}
                            </div>
                            <button
                              type="button"
                              aria-label="关闭成员信息"
                              onClick={() => setInspectedMention(null)}
                              className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                            >
                              <X className="size-3" />
                            </button>
                          </div>
                          <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-muted-foreground">
                            {inspectedMention.subtitle}
                          </p>
                          {inspectedMention.modelId && (
                            <p className="mt-1 truncate text-[10.5px] text-muted-foreground/75">
                              模型：{inspectedMention.modelId}
                            </p>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setInspectedMention(null);
                              onOpenDrawer();
                            }}
                            className="mt-2 text-[11px] font-medium text-sky-600 hover:underline dark:text-sky-400"
                          >
                            查看群组成员与配置 →
                          </button>
                        </div>
                      )}
                    </div>

                    {isSelf && !sameSenderRecent && (
                      <time
                        dateTime={msg.created_at}
                        className="mt-0.5 px-1 text-[10px] tabular-nums text-muted-foreground/50 opacity-0 transition-opacity group-hover/gmsg:opacity-100"
                      >
                        {formatShortTime(msg.created_at)}
                      </time>
                    )}
                  </div>
                </div>
              </React.Fragment>
            );
          })}

        </div>
        </VoiceNoteGroup>
      </div>
      </div>

      {/* Bottom ChatGPT-style Pill Composer + Floating Dynamic Execution Status / Scroll-to-Bottom Button */}
      <div className="shrink-0 px-3 pt-1 pb-3 sm:px-6">
        <div className="relative mx-auto w-full max-w-[1000px]">
          {/* Circular Scroll-to-Bottom Button (when scrolled away from latest & no execution pill is shown) */}
          <ScrollToBottomButton
            visible={!isExecuting && (isAwayFromBottom || hasUnreadNewMessages)}
            hasUnread={hasUnreadNewMessages}
            onClick={() => scrollToLatest("smooth")}
          />

          {/* Independent Floating Dynamic Execution Status Bubble (zero layout shift) */}
          <div
            className={`pointer-events-none absolute bottom-full left-1/2 z-20 mb-2.5 -translate-x-1/2 transition-all duration-200 ${
              isExecuting
                ? "translate-y-0 scale-100 opacity-100"
                : "translate-y-1 scale-95 opacity-0"
            }`}
          >
            {isExecuting && (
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

          {/* Live @mention Popover */}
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

          {/* Plus (+) Extensions Menu Popover (aligned left under far-left + button) */}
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
                    onClick={() => setAttachedFiles((prev) => prev.filter((x) => x.file_id !== f.file_id))}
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

          {replyTo && (
            <div
              data-testid="group-composer-reply-preview"
              className="mb-1.5 flex items-center justify-between gap-2 rounded-2xl bg-white/80 px-3 py-1.5 text-xs text-muted-foreground backdrop-blur-xs dark:bg-[#2c2c2e]/85"
            >
              <div className="min-w-0 flex-1 truncate">
                <span className="font-medium text-foreground">{replyTo.sender_name}</span>
                <span className="mx-1 opacity-60">·</span>
                <span>{singleLineExcerpt(replyTo.content, 80)}</span>
              </div>
              <button
                type="button"
                onClick={() => setReplyTo(null)}
                aria-label="取消引用回复"
                className="shrink-0 cursor-pointer rounded-full p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            </div>
          )}

          {/* Hidden File Input for + Menu */}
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

          {/* Compact Horizontal Pill Composer (layout & control sizing unified with PromptBox) */}
          {(() => {
            const composerExpanded =
              composerFocused || plusMenuOpen || input.trim().length > 0 || attachedFiles.length > 0 || isExecuting;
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
                {/* Left / Bottom-Left: Pure borderless/background-less SVG + Button */}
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

                {/* Middle / Top Row: Auto-Growing Textarea (never disabled while Agents run) */}
                <div
                  className={
                    composerExpanded
                      ? "order-1 w-full px-4 pt-3.5"
                      : "order-2 flex min-w-0 flex-1 items-center py-1"
                  }
                >
                  <textarea
                    ref={inputRef}
                    rows={1}
                    value={input}
                    onChange={(e) => handleInputChange(e.target.value)}
                    onKeyDown={(e) => {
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
                    placeholder="发送群组消息，输入 @ 提及成员或 Agent…"
                    className="block max-h-36 min-h-6 w-full resize-none bg-transparent text-[15px] leading-6 text-foreground outline-none placeholder:text-[#868593]"
                  />
                </div>

                {composerExpanded && <div className="order-3 flex min-w-0 flex-1 items-center gap-1 pt-2.5 pb-2.5" />}

                {/* Right / Bottom-Right: Voice Input -> Send/Stop (exact PromptBox alignment & 36px primary button) */}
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
                          .then((uploaded) => setAttachedFiles((prev) => [...prev, uploaded]))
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

      {/* Independent Top-Right Floating Group Activity Panel (never squeezes chat content) */}
      {activityPanelOpen && (
        <div className="pointer-events-none absolute top-14 right-4 z-30 flex items-start">
          <div className="pointer-events-auto">
            <GroupActivityPanel
              session={session}
              groupId={groupId}
              tasks={tasks}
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
            />
          </div>
        </div>
      )}
    </section>
  );
}
