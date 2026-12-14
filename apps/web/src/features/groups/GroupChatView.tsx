"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AtSign,
  Bot,
  CornerUpLeft,
  Loader2,
  Paperclip,
  Send,
  Settings2,
  Users,
  X,
} from "lucide-react";
import React, { useMemo, useRef, useState } from "react";

import { AssistantMessageContent } from "@/components/chat/AssistantMessageContent";
import type { CitationRef } from "@/components/citation/types";
import {
  type AuthSession,
  type GroupMessageItem,
  type LibraryFile,
  groupsApi,
  uploadLibraryFile,
} from "@/lib/api";

function formatShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function initials(name: string): string {
  const clean = (name || "?").trim();
  return clean.slice(0, 2).toUpperCase();
}

/**
 * Dots-style Instant Messaging Group Chat View (Section 12):
 * - Current user messages right-aligned; other users & persistent Agents left-aligned.
 * - Consecutive same-sender compact grouping (no duplicate avatar/name/timestamp within 3 min).
 * - Live `@mention` picker for Agents and human members.
 * - Reply-quote support, shared attachments, and full citation pill / drawer integration.
 */
export function GroupChatView({
  session,
  groupId,
  onOpenDrawer,
  onSelectCitation,
}: {
  session: AuthSession;
  groupId: string;
  onOpenDrawer: () => void;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
}) {
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [replyTo, setReplyTo] = useState<GroupMessageItem | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<LibraryFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const { data: detail, isLoading: detailLoading } = useQuery({
    queryKey: ["group-detail", session.tenantId, groupId],
    queryFn: () => groupsApi(session).detail(groupId),
  });

  const {
    data: messages = [],
    isLoading: messagesLoading,
    refetch: refetchMessages,
  } = useQuery({
    queryKey: ["group-messages", session.tenantId, groupId],
    queryFn: () => groupsApi(session).messages(groupId),
    refetchInterval: 4000,
  });

  const group = detail?.group;
  const members = detail?.members ?? [];
  const agents = detail?.agents ?? [];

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

  const handleSend = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = input.trim();
    if ((!text && attachedFiles.length === 0) || sending) return;
    setSending(true);
    setError(null);
    try {
      await groupsApi(session).postMessage(groupId, {
        content: text,
        reply_to_node_id: replyTo?.node_id ?? null,
        attachment_ids: attachedFiles.map((f) => f.file_id),
        trigger_agents: true,
      });
      setInput("");
      setReplyTo(null);
      setAttachedFiles([]);
      setMentionQuery(null);
      await refetchMessages();
    } catch (err) {
      setError(err instanceof Error ? err.message : "消息发送失败");
    } finally {
      setSending(false);
    }
  };

  if (detailLoading && !group) {
    return (
      <div className="grid flex-1 place-items-center text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
      </div>
    );
  }

  return (
    <section data-testid="group-chat-view" className="flex min-h-0 flex-1 flex-col">
      {/* Compact Dots-style Group Header */}
      <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border/70 px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-sm font-semibold text-foreground">{group?.name ?? "群组"}</h1>
            <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
              {members.length} 人 · {agents.filter((a) => a.enabled).length} Agent
            </span>
          </div>
          {group?.description && (
            <p className="truncate text-xs text-muted-foreground">{group.description}</p>
          )}
        </div>

        {/* Stacked member & agent avatars */}
        <div className="flex items-center gap-2">
          <div className="hidden items-center -space-x-1.5 sm:flex" aria-label="群组成员">
            {agents.slice(0, 3).map((a) => (
              <span
                key={a.agent_id}
                title={`Agent · ${a.name}`}
                className="flex size-7 items-center justify-center rounded-full border-2 border-background bg-indigo-500/15 text-indigo-600 dark:text-indigo-400"
              >
                <Bot className="size-3.5" />
              </span>
            ))}
            {members.slice(0, 3).map((m) => (
              <span
                key={m.principal_id}
                title={m.display_name || m.email}
                className="flex size-7 items-center justify-center rounded-full border-2 border-background bg-muted text-[10px] font-medium text-foreground"
              >
                {initials(m.display_name || m.email)}
              </span>
            ))}
          </div>
          <button
            type="button"
            onClick={onOpenDrawer}
            aria-label="群组管理"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            <Settings2 className="size-3.5" />
            成员与配置
          </button>
        </div>
      </header>

      {/* Dots-style Instant Messaging Timeline */}
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-4 sm:px-6" aria-label="群组消息">
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-1.5">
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
            const sameSenderRecent =
              Boolean(prev) &&
              prev!.sender_id === msg.sender_id &&
              prev!.sender_kind === msg.sender_kind &&
              !msg.reply_to_node_id &&
              Math.abs(new Date(msg.created_at).getTime() - new Date(prev!.created_at).getTime()) < 180_000;
            const quoted = msg.reply_to_node_id ? msgById.get(msg.reply_to_node_id) ?? null : null;

            return (
              <div
                key={msg.node_id}
                data-testid={`group-msg-${msg.node_id}`}
                data-sender-grouped={sameSenderRecent ? "true" : "false"}
                className={`group flex gap-2.5 ${isSelf ? "justify-end" : "justify-start"} ${
                  sameSenderRecent ? "mt-0.5" : "mt-3"
                }`}
              >
                {/* Left Avatar for others & Agents (placeholder keeps alignment when grouped!) */}
                {!isSelf && (
                  <div className="w-8 shrink-0">
                    {!sameSenderRecent && (
                      <div
                        className={`flex size-8 items-center justify-center rounded-full text-xs font-medium ${
                          isAgent
                            ? "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400"
                            : "bg-neutral-200 text-neutral-700 dark:bg-neutral-800 dark:text-neutral-200"
                        }`}
                      >
                        {isAgent ? <Bot className="size-4" /> : initials(msg.sender_name)}
                      </div>
                    )}
                  </div>
                )}

                <div className={`flex max-w-[82%] flex-col ${isSelf ? "items-end" : "items-start"}`}>
                  {/* Sender Header (only shown on first bubble in a consecutive run) */}
                  {!isSelf && !sameSenderRecent && (
                    <div className="mb-1 flex items-center gap-1.5 px-1 text-[11px] text-muted-foreground">
                      <span className="font-medium text-foreground/90">{msg.sender_name}</span>
                      {isAgent && (
                        <span className="rounded bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-medium text-indigo-600 dark:text-indigo-400">
                          Agent
                        </span>
                      )}
                      {msg.proactive && (
                        <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-600 dark:text-emerald-400">
                          主动汇报
                        </span>
                      )}
                      <time dateTime={msg.created_at} className="tabular-nums opacity-75">
                        {formatShortTime(msg.created_at)}
                      </time>
                    </div>
                  )}

                  {/* Quoted Reply Snippet */}
                  {quoted && (
                    <div className="mb-1 max-w-full truncate rounded-lg border-l-2 border-indigo-400 bg-muted/60 px-2.5 py-1 text-[11px] text-muted-foreground">
                      回复 {quoted.sender_name}：{quoted.content.slice(0, 80)}
                    </div>
                  )}

                  {/* Message Bubble */}
                  <div className="flex items-end gap-1.5">
                    {isSelf && (
                      <button
                        type="button"
                        aria-label="引用回复"
                        onClick={() => setReplyTo(msg)}
                        className="rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-muted group-hover:opacity-100"
                      >
                        <CornerUpLeft className="size-3.5" />
                      </button>
                    )}

                    <div
                      className={`rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed ${
                        isSelf
                          ? "rounded-br-sm bg-neutral-900 text-white dark:bg-neutral-100 dark:text-neutral-900"
                          : "rounded-bl-sm border border-border/70 bg-background text-foreground shadow-2xs"
                      }`}
                    >
                      {isAgent ? (
                        <AssistantMessageContent
                          session={session}
                          runId={msg.run_id}
                          content={msg.content}
                          onSelectCitation={onSelectCitation}
                        />
                      ) : (
                        <p className="whitespace-pre-wrap break-words">{msg.content}</p>
                      )}
                      {msg.attachments.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {msg.attachments.map((att) => (
                            <span
                              key={att.file_id}
                              className="inline-flex items-center gap-1 rounded-lg bg-black/10 px-2 py-0.5 text-xs dark:bg-white/10"
                            >
                              <Paperclip className="size-3" />
                              {att.filename}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>

                    {!isSelf && (
                      <button
                        type="button"
                        aria-label="引用回复"
                        onClick={() => setReplyTo(msg)}
                        className="rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-muted group-hover:opacity-100"
                      >
                        <CornerUpLeft className="size-3.5" />
                      </button>
                    )}
                  </div>

                  {isSelf && !sameSenderRecent && (
                    <time dateTime={msg.created_at} className="mt-0.5 px-1 text-[10px] tabular-nums text-muted-foreground">
                      {formatShortTime(msg.created_at)}
                    </time>
                  )}
                </div>
              </div>
            );
          })}

          {sending && (
            <div className="mt-2 flex items-center gap-2 px-10 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" />
              正在响应群组任务…
            </div>
          )}
        </div>
      </div>

      {/* Bottom IM Composer with @mention Autocomplete & Reply Quote */}
      <div className="shrink-0 border-t border-border/70 bg-background/80 px-3 py-3 sm:px-6">
        <div className="relative mx-auto w-full max-w-3xl">
          {/* Live @mention Popover */}
          {mentionQuery !== null && mentionCandidates.length > 0 && (
            <div
              data-testid="group-mention-popover"
              className="absolute bottom-full left-0 z-30 mb-2 max-h-52 w-72 overflow-y-auto rounded-xl border border-border bg-background p-1 shadow-lg"
            >
              {mentionCandidates.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => insertMention(item.name)}
                  className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs hover:bg-muted"
                >
                  <span
                    className={`flex size-6 shrink-0 items-center justify-center rounded-full ${
                      item.kind === "agent"
                        ? "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400"
                        : "bg-muted text-foreground"
                    }`}
                  >
                    {item.kind === "agent" ? <Bot className="size-3.5" /> : initials(item.name)}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-foreground">{item.name}</div>
                    <div className="truncate text-[10px] text-muted-foreground">{item.subtitle}</div>
                  </div>
                </button>
              ))}
            </div>
          )}

          {replyTo && (
            <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-border bg-muted/50 px-3 py-1.5 text-xs text-muted-foreground">
              <span className="truncate">
                正在回复 <strong className="text-foreground">{replyTo.sender_name}</strong>：{replyTo.content.slice(0, 80)}
              </span>
              <button type="button" onClick={() => setReplyTo(null)} aria-label="取消引用回复">
                <X className="size-3.5" />
              </button>
            </div>
          )}

          {attachedFiles.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5">
              {attachedFiles.map((f) => (
                <span key={f.file_id} className="inline-flex items-center gap-1 rounded-full border border-border bg-background px-2.5 py-1 text-xs">
                  {f.filename}
                  <button
                    type="button"
                    onClick={() => setAttachedFiles((prev) => prev.filter((x) => x.file_id !== f.file_id))}
                  >
                    <X className="size-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          {error && <p role="alert" className="mb-1.5 text-xs text-destructive">{error}</p>}

          <form onSubmit={(e) => void handleSend(e)} className="flex items-end gap-2 rounded-2xl border border-border bg-background px-3 py-2 shadow-2xs">
            <label
              title="添加群组附件"
              className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              {uploading ? <Loader2 className="size-4 animate-spin" /> : <Paperclip className="size-4" />}
              <input
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  void handleUploadFiles(e.target.files);
                  e.target.value = "";
                }}
              />
            </label>
            <button
              type="button"
              title="提及成员或 Agent"
              onClick={() => handleInputChange(`${input}${input && !input.endsWith(" ") ? " " : ""}@`)}
              className="flex size-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <AtSign className="size-4" />
            </button>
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
              className="max-h-32 min-h-[32px] flex-1 resize-none bg-transparent py-1.5 text-sm outline-none placeholder:text-muted-foreground"
            />
            <button
              type="submit"
              disabled={sending || (!input.trim() && attachedFiles.length === 0)}
              aria-label="发送群组消息"
              className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-neutral-900 text-white transition-opacity hover:bg-neutral-800 disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
            >
              <Send className="size-4" />
            </button>
          </form>
        </div>
      </div>
    </section>
  );
}
