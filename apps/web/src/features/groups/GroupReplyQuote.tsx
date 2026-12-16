"use client";

import { Bot, X } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import React from "react";
import { UserAvatar } from "@/components/ui/user-avatar";
import type { AgentAvatarTone } from "@/features/groups/agentAvatar";
import type { GroupMessageItem } from "@/lib/api";

export function ReplyActionIcon({ className = "size-[15px]" }: { className?: string }) {
  return (
    <svg
      width="1em"
      height="1em"
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      className={className}
    >
      <path
        d="M5.33334 5.66669C5.88563 5.66669 6.33334 6.1144 6.33334 6.66669C6.33334 7.61225 6.33389 8.27134 6.36908 8.78724C6.40367 9.29415 6.46835 9.58935 6.56171 9.81474C6.86619 10.5498 7.45021 11.1338 8.18529 11.4383C8.41068 11.5317 8.70588 11.5964 9.21279 11.6309C9.72869 11.6661 10.3878 11.6667 11.3333 11.6667H16.2525L13.9596 9.37379C13.569 8.98327 13.569 8.3501 13.9596 7.95958C14.3501 7.56906 14.9833 7.56906 15.3738 7.95958L19.3738 11.9596C19.7643 12.3501 19.7643 12.9833 19.3738 13.3738L15.3738 17.3738C14.9833 17.7643 14.3501 17.7643 13.9596 17.3738C13.569 16.9833 13.569 16.3501 13.9596 15.9596L16.2525 13.6667H11.2978C10.3961 13.6667 9.66866 13.6667 9.07665 13.6263C8.46791 13.5848 7.92963 13.4972 7.41993 13.2861C6.19479 12.7786 5.22142 11.8052 4.71395 10.5801C4.50282 10.0704 4.41526 9.53212 4.37372 8.92338C4.33333 8.33137 4.33334 7.60396 4.33334 6.7022L4.33334 6.66669C4.33334 6.1144 4.78106 5.66669 5.33334 5.66669Z"
        fill="currentColor"
      />
    </svg>
  );
}

/**
 * Strips Markdown formatting into clean single-line plain text for reply previews.
 */
export function stripMarkdownToPlainText(raw: string): string {
  if (!raw) return "";
  let s = raw.replace(/\r\n?/g, "\n");
  // Fenced code blocks: keep inner text, drop fence lines
  s = s.replace(/```[^\n]*\n?([\s\S]*?)```/g, " $1 ");
  // Images ![alt](url) -> alt or [图片]
  s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, (_, alt: string) => (alt.trim() ? alt.trim() : "[图片]"));
  // Links [label](url) and reference links [label][ref]
  s = s.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
  s = s.replace(/\[([^\]]+)\]\[[^\]]*\]/g, "$1");
  // Line-level Markdown syntax: horizontal rules, table divider lines, headings, blockquotes, lists, tasks
  s = s
    .split("\n")
    .map((line) => {
      if (/^\s*(?:[-*_]\s*){3,}$/.test(line)) return "";
      if (/^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$/.test(line)) return "";
      return line
        .replace(/^\s{0,3}#{1,6}\s+/, "")
        .replace(/^\s*(?:>\s?)+/, "")
        .replace(/^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?/, "")
        .replace(/\|/g, " ");
    })
    .join(" ");
  // Inline code, bold, italic, strikethrough
  s = s.replace(/`([^`]+)`/g, "$1");
  s = s.replace(/(\*\*|__|~~)(.*?)\1/g, "$2");
  s = s.replace(/(^|[^\w])(\*|_)(?=\S)(.+?)(?<=\S)\2(?=$|[^\w])/g, "$1$3");
  // Simple HTML tags & backslash escapes
  s = s.replace(/<\/?[a-zA-Z][^>]*>/g, "");
  s = s.replace(/\\([\\`*_{}[\]()#+\-.!>~|])/g, "$1");
  return s.replace(/\s+/g, " ").trim();
}

function quoteSummary(msg: GroupMessageItem): string {
  const plain = stripMarkdownToPlainText(msg.content || "");
  if (plain) return plain;
  if (msg.attachments && msg.attachments.length > 0) {
    const first = msg.attachments[0]?.filename;
    return first ? `[附件] ${first}` : "（附件消息）";
  }
  return "（附件消息）";
}

export interface GroupComposerReplyBarProps {
  replyTo: GroupMessageItem | null;
  tone: AgentAvatarTone | null;
  onJump: (targetNodeId: string) => void;
  onCancel: () => void;
}

/**
 * Minimal single-line reply context rendered directly inside the top of the group composer:
 * Reply Icon + Member Name (member identity color) + Plain-text single-line summary + ×.
 * No background, no border, no divider, no avatar; zero reserved space when inactive.
 */
export function GroupComposerReplyBar({
  replyTo,
  tone,
  onJump,
  onCancel,
}: GroupComposerReplyBarProps) {
  const reduced = !!useReducedMotion();
  const summary = replyTo ? quoteSummary(replyTo) : "";

  return (
    <AnimatePresence initial={false}>
      {replyTo && (
        <motion.div
          key="composer-reply-context"
          data-testid="group-composer-reply-preview"
          data-reply-target={replyTo.node_id}
          initial={reduced ? { opacity: 1 } : { opacity: 0, height: 0, y: -3 }}
          animate={{ opacity: 1, height: "auto", y: 0 }}
          exit={reduced ? { opacity: 0 } : { opacity: 0, height: 0, y: -3 }}
          transition={reduced ? { duration: 0 } : { duration: 0.15, ease: "easeOut" }}
          className="order-0 w-full overflow-hidden"
        >
          <div className="px-4 pt-3">
            <div className="flex h-[22px] w-full min-w-0 items-center gap-1.5 text-[12px] leading-[22px]">
              <button
                type="button"
                data-testid="group-composer-reply-jump"
                title={`${replyTo.sender_name}：${summary}`}
                aria-label={`定位 ${replyTo.sender_name} 的原消息：${summary}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onJump(replyTo.node_id);
                }}
                className="group/creply flex h-[22px] min-w-0 flex-1 cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-[12px] leading-[22px] shadow-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 rounded-sm"
              >
                <ReplyActionIcon className="size-3.5 shrink-0 text-muted-foreground/70 transition-colors duration-150 group-hover/creply:text-foreground/85" />
                <span
                  data-testid="group-composer-reply-author"
                  className={`max-w-[140px] shrink-0 truncate font-medium ${
                    tone ? tone.nameClass : "text-foreground/80"
                  }`}
                >
                  {replyTo.sender_name}
                </span>
                <span
                  data-testid="group-composer-reply-excerpt"
                  className="min-w-0 flex-1 truncate text-muted-foreground/75 transition-colors duration-150 group-hover/creply:text-foreground/90"
                >
                  {summary}
                </span>
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onCancel();
                }}
                aria-label="取消引用回复"
                title="取消引用回复"
                className="inline-flex size-[22px] shrink-0 cursor-pointer items-center justify-center rounded-sm border-0 bg-transparent p-0 text-muted-foreground/65 transition-colors duration-150 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <X className="size-3.5" strokeWidth={1.75} />
              </button>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export interface GroupReplyQuoteProps {
  messageId: string;
  quoted: GroupMessageItem;
  align: "left" | "right";
  currentUserPrincipalId?: string | null;
  /** Slight extra bottom clearance when floating reactions sit directly on top of the bubble. */
  hasTopReactions?: boolean;
  tone: AgentAvatarTone;
  onJump: (targetNodeId: string) => void;
}

/**
 * Lightweight Discord-style reply reference placed directly above the message bubble
 * (and below the sender header when present):
 * thin L-bent connector (╰─) + 16px micro avatar + quoted sender name + single-line excerpt.
 * No background fill, no outer border, no shadow.
 */
export function GroupReplyQuote({
  messageId,
  quoted,
  align,
  currentUserPrincipalId,
  hasTopReactions = false,
  tone,
  onJump,
}: GroupReplyQuoteProps) {
  const isRight = align === "right";
  const quotedIsAgent = quoted.sender_kind === "agent" || quoted.role === "assistant";
  const summary = quoteSummary(quoted);

  return (
    <div
      className={`flex max-w-full min-w-0 items-center px-1 ${
        hasTopReactions ? "mb-2.5" : "mb-1.5"
      } ${isRight ? "justify-end self-end" : "justify-start self-start"}`}
    >
      <button
        type="button"
        data-testid={`group-quote-${messageId}`}
        data-reply-target={quoted.node_id}
        data-reply-align={align}
        title={`${quoted.sender_name}: ${summary}`}
        aria-label={`跳转到 ${quoted.sender_name} 的原消息：${summary}`}
        onClick={(e) => {
          e.stopPropagation();
          onJump(quoted.node_id);
        }}
        className="group/reply inline-flex max-w-full min-w-0 cursor-pointer items-center gap-1.5 rounded-sm border-0 bg-transparent p-0 text-left text-[12px] leading-4 text-muted-foreground/75 shadow-none transition-colors duration-150 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
      >
        <svg
          width="14"
          height="12"
          viewBox="0 0 14 12"
          fill="none"
          aria-hidden="true"
          data-testid={`group-quote-connector-${messageId}`}
          className="shrink-0 self-start text-foreground/28 transition-colors duration-150 group-hover/reply:text-foreground/55"
        >
          <path
            d="M1.5 1V4.5C1.5 6.70914 3.29086 8.5 5.5 8.5H13"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
          />
        </svg>
        {quotedIsAgent ? (
          <span
            data-testid={`group-quote-avatar-${messageId}`}
            aria-hidden="true"
            className={`inline-flex size-4 shrink-0 items-center justify-center overflow-hidden rounded-full ${tone.avatarClass}`}
          >
            <Bot className="size-2.5" strokeWidth={2.2} />
          </span>
        ) : (
          <span
            data-testid={`group-quote-avatar-${messageId}`}
            aria-hidden="true"
            className="inline-flex size-4 shrink-0 items-center justify-center"
          >
            <UserAvatar
              name={quoted.sender_name}
              principalId={quoted.sender_id}
              currentUserPrincipalId={currentUserPrincipalId}
              imageOverride={quoted.sender_avatar || undefined}
              size="2xs"
            />
          </span>
        )}
        <span
          data-testid={`group-quote-author-${messageId}`}
          className="max-w-[140px] shrink-0 truncate font-medium text-foreground/70 transition-colors duration-150 group-hover/reply:text-foreground"
        >
          {quoted.sender_name}
        </span>
        <span
          data-testid={`group-quote-excerpt-${messageId}`}
          className="min-w-0 truncate text-muted-foreground/75 transition-colors duration-150 group-hover/reply:text-foreground/90"
        >
          {summary}
        </span>
      </button>
    </div>
  );
}
