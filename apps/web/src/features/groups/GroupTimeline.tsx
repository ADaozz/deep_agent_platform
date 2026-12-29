"use client";

import { useQueryClient } from "@tanstack/react-query";
import { AtSign, Bot, Check, Copy, Ellipsis, SmilePlus, Users, X } from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import {
  ChatAttachmentDeck,
  messageAttachmentToDeckItem,
  messageAttachmentToLibraryFile,
} from "@/components/chat/ChatAttachmentDeck";
import { messageAttachments, MessageMedia } from "@/components/chat/MediaAttachment";
import type { CitationRef } from "@/components/citation/types";
import { VoiceNoteGroup } from "@/components/ui/voice-note";
import { UserAvatar } from "@/components/ui/user-avatar";
import { type AgentAvatarTone, getAgentAvatarTone } from "@/features/groups/agentAvatar";
import { GroupReplyQuote, ReplyActionIcon } from "@/features/groups/GroupReplyQuote";
import { FilePreviewModal } from "@/features/knowledge/FilePreviewModal";
import {
  type AuthSession,
  type GroupDetailResponse,
  type GroupAgentItem,
  type GroupMemberItem,
  type GroupMessageItem,
  type GroupReactionSummary,
  type LibraryFile,
  type ManagedSessionItem,
  groupsApi,
} from "@/lib/api";
import { useDismiss } from "@/components/ui/useDismiss";
import { copyTextToClipboard } from "@/lib/clipboard";

const QUICK_EMOJIS = ["❤️", "👍", "👎", "‼️", "😂", "✅"] as const;
const MORE_EMOJIS = ["🔥", "🎉", "🚀", "💡", "🙏", "👏", "👀", "🤔", "😮", "😅", "💯", "✨"] as const;
const MAX_VISIBLE_REACTIONS = 3;
const MENTION_SPLIT_RE = /(@[A-Za-z0-9_\u4e00-\u9fff-]+)/g;
const MILESTONE_SESSION_RE = /^托管会话「([^」]+)」/;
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

export function singleLineExcerpt(text: string, maxLen = 90): string {
  const collapsed = (text || "").replace(/\s+/g, " ").trim();
  if (!collapsed) return "（附件消息）";
  return collapsed.length > maxLen ? `${collapsed.slice(0, maxLen)}…` : collapsed;
}

interface TimelineProps {
  session: AuthSession;
  groupId: string;
  detail?: GroupDetailResponse;
  queryKey: string[];
  messages: GroupMessageItem[];
  messagesLoading: boolean;
  agentToneMap: Map<string, AgentAvatarTone>;
  managedSessions?: ManagedSessionItem[];
  onOpenManagedSession?: (conversationId: string, branchId?: string) => void;
  msgRefs: React.RefObject<Map<string, HTMLDivElement>>;
  scrollContainerRef: React.RefObject<HTMLDivElement | null>;
  highlightedNodeId: string | null;
  highlightSeq?: number;
  onOpenDrawer: () => void;
  onReply: (msg: GroupMessageItem) => void;
  onMention: (name: string) => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
  handleJumpToMessage: (nodeId: string) => void;
  setError: (message: string) => void;
}

export const GroupTimeline = React.memo(function GroupTimeline({
  session, groupId, detail, queryKey, messages, messagesLoading, agentToneMap,
  managedSessions = [], onOpenManagedSession,
  msgRefs, scrollContainerRef, highlightedNodeId, highlightSeq = 0, onReply, onMention, onSelectCitation,
  handleJumpToMessage, setError, onOpenDrawer,
}: TimelineProps) {
  const managedSessionById = useMemo(
    () =>
      new Map(
        (Array.isArray(managedSessions) ? managedSessions : []).map((s) => [s.conversation_id, s]),
      ),
    [managedSessions],
  );
  const queryClient = useQueryClient();
  const { group, members = [], agents = [] } = detail ?? {};
  const [emojiPickerNodeId, setEmojiPickerNodeId] = useState<string | null>(null);
  const [emojiExpanded, setEmojiExpanded] = useState(false);
  const [emojiPickerPlacement, setEmojiPickerPlacement] = useState<"top" | "bottom">("top");
  const [moreMenuNodeId, setMoreMenuNodeId] = useState<string | null>(null);
  const [activeActionNodeId, setActiveActionNodeId] = useState<string | null>(null);
  const [copiedNodeId, setCopiedNodeId] = useState<string | null>(null);
  const [inspectedReactionKey, setInspectedReactionKey] = useState<string | null>(null);
  const [expandedReactionsNodeId, setExpandedReactionsNodeId] = useState<string | null>(null);
  const [previewGroupFile, setPreviewGroupFile] = useState<LibraryFile | null>(null);
  const [inspectedMention, setInspectedMention] = useState<{
    nodeId: string;
    name: string;
    kind: "agent" | "user" | "team" | "all";
    subtitle: string;
    modelId?: string;
    isDefault?: boolean;
    anchor?: "header" | "mention";
  } | null>(null);

  function closeActions() {
    setMoreMenuNodeId(null);
    setEmojiPickerNodeId(null);
    setEmojiExpanded(false);
    setActiveActionNodeId(null);
    setInspectedReactionKey(null);
    setExpandedReactionsNodeId(null);
    setInspectedMention(null);
  }

  useDismiss(
    !!(emojiPickerNodeId || moreMenuNodeId || inspectedReactionKey || expandedReactionsNodeId || inspectedMention),
    "[data-group-floating-popover]",
    closeActions,
  );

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

  const msgById = useMemo(() => new Map(messages.map((m) => [m.node_id, m])), [messages]);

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

  const copyTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(copyTimer.current), []);

  const handleCopyMessage = async (msg: GroupMessageItem) => {
    const ok = await copyTextToClipboard(msg.content);
    setMoreMenuNodeId(null);
    if (ok) {
      setCopiedNodeId(msg.node_id);
      window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => {
        setCopiedNodeId((cur) => (cur === msg.node_id ? null : cur));
      }, 1500);
    }
  };

  return (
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
              className={`group/gmsg flex gap-2.5 ${
                isSelf ? "justify-end" : "justify-start"
              } ${sameSenderRecent ? "mt-0.5" : "mt-3.5"}`}
            >
              {!isSelf && (
                <div className="w-9 shrink-0 pt-0.5" data-testid={`group-msg-avatar-col-${msg.node_id}`}>
                  {!sameSenderRecent && memberTone && (
                    <button
                      type="button"
                      data-testid={`group-msg-avatar-${msg.node_id}`}
                      data-agent-tone={memberTone.id}
                      data-group-floating-popover
                      aria-label={`查看 ${msg.sender_name} 成员信息`}
                      onClick={() => handleInspectSender(msg)}
                      className={`flex size-9 cursor-pointer items-center justify-center rounded-full text-xs font-medium transition-opacity hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 ${
                        isAgent ? memberTone.avatarClass : ""
                      }`}
                    >
                      {isAgent ? (
                        <Bot className="size-[18px]" />
                      ) : (
                        <UserAvatar
                          name={msg.sender_name}
                          principalId={msg.sender_id}
                          currentUserPrincipalId={session.principalId}
                          imageOverride={msg.sender_avatar || undefined}
                          className="size-9 text-xs"
                        />
                      )}
                    </button>
                  )}
                </div>
              )}

              <div className={`flex max-w-[85%] flex-col ${isSelf ? "items-end" : "items-start"}`}>
                {!isSelf && !sameSenderRecent && memberTone && (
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
                {quoted && (
                  <GroupReplyQuote
                    messageId={msg.node_id}
                    quoted={quoted}
                    align={isSelf ? "right" : "left"}
                    currentUserPrincipalId={session.principalId}
                    hasTopReactions={reactions.length > 0}
                    tone={getAgentAvatarTone(quoted.sender_id || quoted.sender_name, agentToneMap)}
                    onJump={handleJumpToMessage}
                  />
                )}
                <div className="relative max-w-full">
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
                      onClick={() => { closeActions(); onReply(msg); }}
                      className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                    >
                      <ReplyActionIcon className="size-[15px]" />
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
                          onClick={() => { closeActions(); onMention(msg.sender_name); }}
                          className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                        >
                          <AtSign className="size-3.5 text-muted-foreground" />
                          <span>{isAgent ? "提及此 Agent" : "提及此成员"}</span>
                        </button>
                      </div>
                    )}
                  </div>
                  {(() => {
                    const media = messageAttachments(msg.attachments);
                    const { images, videos, audio: audioAttachments, files: otherAttachments } = media;
                    const nonAudioAttachments = [...images, ...videos, ...otherAttachments];
                    const useDeck = otherAttachments.length > 0 || nonAudioAttachments.length >= 2;
                    const inlineMedia = useDeck
                      ? { images: [], videos: [], audio: audioAttachments, files: [], hasMedia: audioAttachments.length > 0 }
                      : media;
                    const hasText = msg.content.trim().length > 0;
                    const isPureMedia =
                      !isAgent &&
                      !useDeck &&
                      inlineMedia.hasMedia &&
                      !hasText;

                    const spotlightClass = isHighlighted
                      ? highlightSeq % 2 === 0
                        ? "dap-msg-spotlight-a"
                        : "dap-msg-spotlight-b"
                      : "";

                    if (isPureMedia) {
                      return (
                        <div
                          data-testid={`group-bubble-${msg.node_id}`}
                          data-voice-bubble={audioAttachments.length > 0 ? "true" : undefined}
                          data-media-bubble="true"
                          data-bubble-tone={isSelf ? "self" : "other"}
                          data-spotlight={isHighlighted ? "true" : "false"}
                          onClick={(e) => {
                            if ((e.target as HTMLElement).closest("button, a, video, [role='slider']")) return;
                            setActiveActionNodeId((cur) => (cur === msg.node_id ? null : msg.node_id));
                          }}
                          className={`flex flex-col gap-1.5 rounded-[20px] ${isSelf ? "items-end" : "items-start"} ${spotlightClass}`}
                        >
                          <MessageMedia session={session} media={inlineMedia} accent={isSelf ? "#129bf2" : undefined} />
                        </div>
                      );
                    }

                    const renderedDeck = useDeck && (
                      <ChatAttachmentDeck
                        session={session}
                        items={nonAudioAttachments.map(messageAttachmentToDeckItem)}
                        align={isSelf ? "end" : "start"}
                        onSelectItem={(item) => {
                          const found = nonAudioAttachments.find((a) => a.file_id === item.id);
                          if (found) {
                            setPreviewGroupFile(messageAttachmentToLibraryFile(found, session.workspaceId));
                          }
                        }}
                      />
                    );

                    const showBubble = isAgent || hasText || inlineMedia.hasMedia;
                    const milestoneSession: ManagedSessionItem | null = (() => {
                      if (!isAgent || !onOpenManagedSession || !Array.isArray(managedSessions) || managedSessions.length === 0) {
                        return null;
                      }
                      const m = msg.content.trim().match(MILESTONE_SESSION_RE);
                      if (!m) return null;
                      const convIds = msg.content.match(/conv_[a-zA-Z0-9]+/g) ?? [];
                      for (const cid of convIds) {
                        const hit = managedSessionById.get(cid);
                        if (hit) return hit;
                      }
                      const targetTitle = m[1].trim();
                      const exactWithAgent = managedSessions.find(
                        (s) => s.title.trim() === targetTitle && (!msg.sender_id || s.manager_agent_id === msg.sender_id),
                      );
                      return exactWithAgent ?? managedSessions.find((s) => s.title.trim() === targetTitle) ?? null;
                    })();

                    return (
                      <div className={`flex flex-col gap-1.5 ${isSelf ? "items-end" : "items-start"}`}>
                        {renderedDeck}
                        {showBubble && (
                          <div
                            data-testid={`group-bubble-${msg.node_id}`}
                            data-bubble-tone={isSelf ? "self" : "other"}
                            data-spotlight={isHighlighted ? "true" : "false"}
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest("button, a, video, [role='slider']")) return;
                              setActiveActionNodeId((cur) => (cur === msg.node_id ? null : msg.node_id));
                            }}
                            className={`rounded-[20px] px-4 py-2 text-sm leading-relaxed ${
                              isSelf
                                ? "bg-[#129bf2] text-white dark:bg-[#0ea5e9] dark:text-white"
                                : "bg-[#f6f6f7] text-neutral-900 dark:bg-[#2c2c2e] dark:text-neutral-100"
                            } ${spotlightClass}`}
                          >
                            {inlineMedia.hasMedia && (
                              <div className={hasText ? "mb-2 flex flex-col gap-1.5" : "flex flex-col gap-1.5"}>
                                <MessageMedia session={session} media={inlineMedia} compact accent={isSelf ? "#129bf2" : undefined} />
                              </div>
                            )}

                            {isAgent ? (
                              milestoneSession && onOpenManagedSession ? (() => {
                                const borderClass =
                                  milestoneSession.session_status === "completed"
                                    ? "border-emerald-500/55 hover:border-emerald-500/80 dark:border-emerald-400/50 dark:hover:border-emerald-400/75"
                                    : milestoneSession.session_status === "running"
                                      ? "border-sky-500/55 hover:border-sky-500/80 dark:border-sky-400/50 dark:hover:border-sky-400/75"
                                      : milestoneSession.session_status === "waiting" || milestoneSession.session_status === "paused"
                                        ? "border-amber-500/55 hover:border-amber-500/80 dark:border-amber-400/50 dark:hover:border-amber-400/75"
                                        : milestoneSession.session_status === "failed"
                                          ? "border-rose-500/55 hover:border-rose-500/80 dark:border-rose-400/50 dark:hover:border-rose-400/75"
                                          : "border-black/15 hover:border-black/25 dark:border-white/20 dark:hover:border-white/35";
                                const statusSuffix =
                                  milestoneSession.session_status === "completed"
                                    ? "已完成"
                                    : milestoneSession.session_status === "running"
                                      ? "执行中"
                                      : milestoneSession.session_status === "waiting"
                                        ? "待处理"
                                        : milestoneSession.session_status === "paused"
                                          ? "已暂停"
                                          : milestoneSession.session_status === "failed"
                                            ? "执行中断"
                                            : milestoneSession.session_status === "cancelled"
                                              ? "已终止"
                                              : "待命中";
                                return (
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <button
                                      type="button"
                                      title={`查看「${milestoneSession.title}」执行过程`}
                                      data-testid={`group-msg-managed-session-${milestoneSession.conversation_id}`}
                                      onClick={() => onOpenManagedSession(milestoneSession.conversation_id, milestoneSession.branch_id)}
                                      className={`inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-lg border bg-black/[0.03] px-2.5 py-0.5 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-black/[0.06] dark:bg-white/[0.05] dark:hover:bg-white/[0.1] ${borderClass}`}
                                    >
                                      <Bot className="size-3.5 shrink-0 text-muted-foreground" />
                                      <span className="max-w-[260px] truncate">{milestoneSession.title}</span>
                                    </button>
                                    <span className="text-sm text-foreground/90">{statusSuffix}</span>
                                  </div>
                                );
                              })() : (
                                <AssistantMessageContent
                                  session={session}
                                  runId={msg.run_id}
                                  content={msg.content}
                                  onSelectCitation={onSelectCitation}
                                />
                              )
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
                          </div>
                        )}
                      </div>
                    );
                  })()}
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
    <FilePreviewModal
      session={session}
      file={previewGroupFile}
      onClose={() => setPreviewGroupFile(null)}
    />
    </VoiceNoteGroup>
  );
});
