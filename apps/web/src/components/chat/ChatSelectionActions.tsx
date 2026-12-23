"use client";

import { AtSign, Bot, Check, Copy, Loader2, MessageSquareQuote, Send } from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { UserAvatar } from "@/components/ui/user-avatar";
import { buildParticipantToneMap, getAgentAvatarTone } from "@/features/groups/agentAvatar";

export interface SelectionQuoteContext {
  text: string;
  nodeId?: string | null;
}

export interface QuoteMentionCandidate {
  id: string;
  name: string;
  subtitle: string;
  kind: "agent" | "user";
}

export function formatQuotedComment(quoteText: string, comment: string): string {
  const quotedLines = quoteText
    .trim()
    .split(/\r?\n/)
    .map((line) => `> ${line}`)
    .join("\n");
  const trimmed = comment.trim();
  return trimmed ? `${quotedLines}\n\n${trimmed}` : quotedLines;
}

function isInsideEditable(node: Node | null): boolean {
  const el = node instanceof Element ? node : node?.parentElement;
  if (!el) return false;
  return Boolean(el.closest("input, textarea, [contenteditable='true'], [role='dialog']"));
}

function resolveGroupNodeId(node: Node | null): string | null {
  const el = node instanceof Element ? node : node?.parentElement;
  if (!el) return null;
  const bubble = el.closest("[data-testid^='group-bubble-']");
  const testId = bubble?.getAttribute("data-testid");
  if (!testId || !testId.startsWith("group-bubble-")) return null;
  return testId.slice("group-bubble-".length) || null;
}

export interface ChatSelectionToolbarProps {
  containerRef: React.RefObject<HTMLElement | null>;
  onComment: (ctx: SelectionQuoteContext) => void;
  disabled?: boolean;
}

const TOOLBAR_WIDTH = 152;
const TOOLBAR_HEIGHT = 38;

export function ChatSelectionToolbar({
  containerRef,
  onComment,
  disabled = false,
}: ChatSelectionToolbarProps) {
  const [selectionState, setSelectionState] = useState<{
    text: string;
    nodeId: string | null;
    top: number;
    left: number;
  } | null>(null);
  const [copied, setCopied] = useState(false);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const copyTimerRef = useRef<number | undefined>(undefined);

  const dismiss = useCallback(() => {
    setSelectionState(null);
    setCopied(false);
  }, []);

  const syncSelection = useCallback(() => {
    if (disabled || typeof window === "undefined") {
      dismiss();
      return;
    }
    const container = containerRef.current;
    if (!container) {
      dismiss();
      return;
    }
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      dismiss();
      return;
    }
    const text = sel.toString().trim();
    if (!text) {
      dismiss();
      return;
    }
    const range = sel.getRangeAt(0);
    const common = range.commonAncestorContainer;
    if (!container.contains(common) || isInsideEditable(common)) {
      dismiss();
      return;
    }
    let rect = range.getBoundingClientRect();
    if ((!rect || (rect.width === 0 && rect.height === 0)) && typeof range.getClientRects === "function") {
      const first = range.getClientRects()[0];
      if (first) rect = first;
    }
    if (!rect || (rect.width === 0 && rect.height === 0)) {
      dismiss();
      return;
    }

    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = rect.left + rect.width / 2 - TOOLBAR_WIDTH / 2;
    left = Math.max(8, Math.min(left, vw - TOOLBAR_WIDTH - 8));
    let top = rect.top - TOOLBAR_HEIGHT - 10;
    if (top < 8) {
      top = Math.min(vh - TOOLBAR_HEIGHT - 8, rect.bottom + 10);
    }

    setCopied(false);
    setSelectionState({
      text,
      nodeId: resolveGroupNodeId(common),
      top,
      left,
    });
  }, [containerRef, disabled, dismiss]);

  useEffect(() => {
    if (disabled) {
      dismiss();
      return;
    }
    const onPointerUp = (event: MouseEvent) => {
      if (toolbarRef.current?.contains(event.target as Node | null)) return;
      window.requestAnimationFrame(syncSelection);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        dismiss();
        return;
      }
      if (event.shiftKey || event.key === "a" || event.key === "A") {
        window.requestAnimationFrame(syncSelection);
      }
    };
    const onSelectionChange = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.toString().trim()) {
        dismiss();
      }
    };
    const onMouseDown = (event: MouseEvent) => {
      if (toolbarRef.current?.contains(event.target as Node | null)) return;
      dismiss();
    };
    const container = containerRef.current;
    const onScroll = () => dismiss();

    document.addEventListener("mouseup", onPointerUp);
    document.addEventListener("keyup", onKeyUp);
    document.addEventListener("selectionchange", onSelectionChange);
    document.addEventListener("mousedown", onMouseDown);
    container?.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      document.removeEventListener("mouseup", onPointerUp);
      document.removeEventListener("keyup", onKeyUp);
      document.removeEventListener("selectionchange", onSelectionChange);
      document.removeEventListener("mousedown", onMouseDown);
      container?.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [containerRef, disabled, dismiss, syncSelection]);

  useEffect(() => () => window.clearTimeout(copyTimerRef.current), []);

  const handleCopy = async () => {
    if (!selectionState) return;
    try {
      await navigator.clipboard.writeText(selectionState.text);
    } catch {
      // ignore clipboard errors in restricted environments
    }
    setCopied(true);
    window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => {
      window.getSelection()?.removeAllRanges();
      dismiss();
    }, 700);
  };

  const handleComment = () => {
    if (!selectionState) return;
    const ctx: SelectionQuoteContext = {
      text: selectionState.text,
      nodeId: selectionState.nodeId,
    };
    window.getSelection()?.removeAllRanges();
    dismiss();
    onComment(ctx);
  };

  if (!selectionState || typeof document === "undefined") return null;

  return createPortal(
    <div
      ref={toolbarRef}
      role="toolbar"
      aria-label="选中文本操作"
      data-testid="chat-selection-toolbar"
      style={{ top: selectionState.top, left: selectionState.left }}
      className="fixed z-[130] inline-flex items-center gap-0.5 rounded-full border border-border/80 bg-popover/95 p-1 text-xs font-medium text-popover-foreground shadow-xl backdrop-blur-md"
    >
      <button
        type="button"
        data-testid="chat-selection-comment-btn"
        onMouseDown={(e) => e.preventDefault()}
        onClick={handleComment}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-full px-2.5 py-1 text-foreground transition-colors hover:bg-accent"
      >
        <MessageSquareQuote className="size-3.5 text-amber-500" />
        <span>评论</span>
      </button>
      <span className="h-3.5 w-px bg-border/80" aria-hidden="true" />
      <button
        type="button"
        data-testid="chat-selection-copy-btn"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => void handleCopy()}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-full px-2.5 py-1 text-foreground transition-colors hover:bg-accent"
      >
        {copied ? (
          <Check className="size-3.5 text-emerald-500" />
        ) : (
          <Copy className="size-3.5 text-muted-foreground" />
        )}
        <span>{copied ? "已复制" : "复制"}</span>
      </button>
    </div>,
    document.body,
  );
}

export function QuoteCommentModal({
  quoteText,
  mentionCandidates = [],
  currentUserPrincipalId = "",
  agentToneMap,
  onSend,
  resolve,
  dismiss,
}: {
  quoteText: string;
  mentionCandidates?: QuoteMentionCandidate[];
  currentUserPrincipalId?: string;
  agentToneMap?: ReturnType<typeof buildParticipantToneMap>;
  onSend: (formattedContent: string) => Promise<void> | void;
} & ModalComponentProps<void>) {
  const [comment, setComment] = useState("");
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const supportsMention = mentionCandidates.length > 0;

  useEffect(() => {
    const id = window.requestAnimationFrame(() => {
      textareaRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(id);
  }, []);

  const filteredMentions = useMemo(() => {
    if (!supportsMention || mentionQuery === null) return [];
    const q = mentionQuery.trim().toLowerCase();
    if (!q) return mentionCandidates;
    return mentionCandidates.filter(
      (item) =>
        item.name.toLowerCase().includes(q) || item.subtitle.toLowerCase().includes(q),
    );
  }, [supportsMention, mentionCandidates, mentionQuery]);

  const handleChange = (val: string) => {
    setComment(val);
    setError(null);
    if (!supportsMention) return;
    const match = val.match(/(?:^|\s)@([^\s@]*)$/);
    setMentionQuery(match ? match[1] : null);
    setMentionIndex(0);
  };

  const insertMention = (name: string) => {
    const next = comment.match(/(?:^|\s)@([^\s@]*)$/)
      ? comment.replace(/(^|\s)@([^\s@]*)$/, `$1@${name} `)
      : `${comment}${comment && !comment.endsWith(" ") ? " " : ""}@${name} `;
    setComment(next);
    setMentionQuery(null);
    setMentionIndex(0);
    textareaRef.current?.focus();
  };

  const triggerMentionPicker = () => {
    if (!supportsMention) return;
    if (mentionQuery !== null) {
      setMentionQuery(null);
      return;
    }
    const next = comment.endsWith("@")
      ? comment
      : `${comment}${comment && !comment.endsWith(" ") ? " " : ""}@`;
    setComment(next);
    setMentionQuery("");
    setMentionIndex(0);
    textareaRef.current?.focus();
  };

  const handleSubmit = async () => {
    const trimmed = comment.trim();
    if (!trimmed || sending) return;
    setSending(true);
    setError(null);
    try {
      const formatted = formatQuotedComment(quoteText, trimmed);
      await onSend(formatted);
      resolve();
    } catch (err) {
      setError(err instanceof Error ? err.message : "发送失败，请重试");
      setSending(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="quote-comment-modal">
      <div className="flex items-center gap-2">
        <MessageSquareQuote className="size-4 text-amber-500" />
        <h2 className="text-base font-semibold text-foreground">引用评论</h2>
      </div>

      <div
        data-testid="quote-comment-excerpt"
        className="max-h-36 overflow-y-auto rounded-xl border border-border/70 border-l-2 border-l-amber-500/80 bg-background/80 px-3 py-2.5 text-xs leading-relaxed whitespace-pre-wrap text-muted-foreground"
      >
        {quoteText}
      </div>

      <div className="relative">
        {supportsMention && mentionQuery !== null && filteredMentions.length > 0 && (
          <div
            data-testid="quote-comment-mention-popover"
            role="listbox"
            aria-label="提及成员或 Agent"
            className="mb-2 max-h-44 overflow-y-auto rounded-xl border border-border bg-popover p-1 shadow-lg"
          >
            {filteredMentions.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={idx === mentionIndex}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => insertMention(item.name)}
                className={`flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                  idx === mentionIndex ? "bg-accent text-accent-foreground" : "hover:bg-muted"
                }`}
              >
                {item.kind === "agent" ? (
                  <span
                    className={`flex size-6 shrink-0 items-center justify-center rounded-full ${
                      agentToneMap
                        ? getAgentAvatarTone(item.id, agentToneMap).avatarClass
                        : "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400"
                    }`}
                  >
                    <Bot className="size-3.5" />
                  </span>
                ) : (
                  <UserAvatar
                    name={item.name}
                    principalId={item.id}
                    currentUserPrincipalId={currentUserPrincipalId}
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

        <textarea
          ref={textareaRef}
          rows={3}
          aria-label="输入评论内容"
          value={comment}
          disabled={sending}
          onChange={(e) => handleChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (supportsMention && mentionQuery !== null && filteredMentions.length > 0) {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setMentionIndex((cur) => (cur + 1) % filteredMentions.length);
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setMentionIndex((cur) => (cur - 1 + filteredMentions.length) % filteredMentions.length);
                return;
              }
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                insertMention(filteredMentions[mentionIndex].name);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                setMentionQuery(null);
                return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void handleSubmit();
            }
          }}
          placeholder={supportsMention ? "输入评论，输入 @ 可提及成员或 Agent…" : "输入评论内容…"}
          className="w-full resize-none rounded-xl border border-border/80 bg-background p-3 text-sm text-foreground outline-none focus:border-foreground/40"
        />
      </div>

      {error && (
        <p role="alert" className="text-xs text-rose-600 dark:text-rose-400">
          {error}
        </p>
      )}

      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {supportsMention && (
            <button
              type="button"
              data-testid="quote-comment-mention-btn"
              onClick={triggerMentionPicker}
              disabled={sending}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-accent"
            >
              <AtSign className="size-3.5 text-muted-foreground" />
              <span>提及</span>
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={dismiss}
            disabled={sending}
            className="cursor-pointer rounded-xl px-3.5 py-1.5 text-sm text-muted-foreground hover:bg-background/70"
          >
            取消
          </button>
          <button
            type="button"
            data-testid="quote-comment-send-btn"
            disabled={!comment.trim() || sending}
            onClick={() => void handleSubmit()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-foreground px-4 py-1.5 text-sm font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {sending ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
            <span>发送</span>
          </button>
        </div>
      </div>
    </div>
  );
}
