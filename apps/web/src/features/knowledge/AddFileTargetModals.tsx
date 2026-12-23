"use client";

import { MessageSquare, MessageSquarePlus, Plus, Search, Users } from "lucide-react";
import React, { useMemo, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import type { ConversationItem, GroupItem, LibraryFile } from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";

export type AddFileToConversationResult =
  | { kind: "new" }
  | { kind: "existing"; conversation: ConversationItem };

export function AddFileToConversationModal({
  file,
  conversations,
  resolve,
  dismiss,
}: {
  file: LibraryFile;
  conversations: ConversationItem[];
} & ModalComponentProps<AddFileToConversationResult>) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = conversations.filter((c) => c.manager_kind !== "group_agent");
    if (!q) return list;
    return list.filter((c) => c.title.toLowerCase().includes(q));
  }, [conversations, query]);

  return (
    <div className="space-y-4" data-testid="add-file-to-conversation-modal">
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-foreground">添加到对话</h2>
        <p className="truncate text-xs text-muted-foreground" title={file.filename}>
          {file.filename}
        </p>
      </div>

      <button
        type="button"
        data-testid="add-file-new-conversation-btn"
        onClick={() => resolve({ kind: "new" })}
        className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl border border-border/80 bg-background px-3.5 py-2.5 text-left text-sm font-medium text-foreground transition-colors hover:bg-accent"
      >
        <MessageSquarePlus className="size-4 shrink-0" />
        <span className="flex-1">新建对话</span>
        <Plus className="size-4 shrink-0 text-muted-foreground" />
      </button>

      <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-background px-3 py-2">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索已有对话…"
          aria-label="搜索已有对话"
          className="w-full bg-transparent text-sm outline-none"
        />
      </div>

      <div className="max-h-64 space-y-1 overflow-y-auto">
        {filtered.length === 0 ? (
          <div className="py-6 text-center text-xs text-muted-foreground">
            {query.trim() ? "未找到匹配的对话" : "暂无已有对话"}
          </div>
        ) : (
          filtered.map((conv) => (
            <button
              key={conv.conversation_id}
              type="button"
              data-testid={`add-file-conv-option-${conv.conversation_id}`}
              onClick={() => resolve({ kind: "existing", conversation: conv })}
              className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-sm transition-colors hover:bg-background/80"
            >
              <span className="flex min-w-0 items-center gap-2">
                <MessageSquare className="size-4 shrink-0 text-muted-foreground" />
                <span className="truncate">{conv.title}</span>
              </span>
              {conv.updated_at && (
                <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                  {formatRelativeActivity(conv.updated_at)}
                </span>
              )}
            </button>
          ))
        )}
      </div>

      <div className="flex justify-end">
        <button
          type="button"
          onClick={dismiss}
          className="cursor-pointer rounded-xl px-3.5 py-1.5 text-sm text-muted-foreground hover:bg-background/70"
        >
          取消
        </button>
      </div>
    </div>
  );
}

export type AddFileToGroupResult =
  | { kind: "new" }
  | { kind: "existing"; group: GroupItem };

export function AddFileToGroupModal({
  file,
  groups,
  resolve,
  dismiss,
}: {
  file: LibraryFile;
  groups: GroupItem[];
} & ModalComponentProps<AddFileToGroupResult>) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = groups.filter((g) => !g.archived);
    if (!q) return list;
    return list.filter(
      (g) => g.name.toLowerCase().includes(q) || (g.description || "").toLowerCase().includes(q),
    );
  }, [groups, query]);

  return (
    <div className="space-y-4" data-testid="add-file-to-group-modal">
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-foreground">添加到群聊</h2>
        <p className="truncate text-xs text-muted-foreground" title={file.filename}>
          {file.filename}
        </p>
      </div>

      <button
        type="button"
        data-testid="add-file-new-group-btn"
        onClick={() => resolve({ kind: "new" })}
        className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl border border-border/80 bg-background px-3.5 py-2.5 text-left text-sm font-medium text-foreground transition-colors hover:bg-accent"
      >
        <Users className="size-4 shrink-0" />
        <span className="flex-1">新建群聊</span>
        <Plus className="size-4 shrink-0 text-muted-foreground" />
      </button>

      <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-background px-3 py-2">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索已有群聊…"
          aria-label="搜索已有群聊"
          className="w-full bg-transparent text-sm outline-none"
        />
      </div>

      <div className="max-h-64 space-y-1 overflow-y-auto">
        {filtered.length === 0 ? (
          <div className="py-6 text-center text-xs text-muted-foreground">
            {query.trim() ? "未找到匹配的群聊" : "暂无已有群聊"}
          </div>
        ) : (
          filtered.map((group) => (
            <button
              key={group.group_id}
              type="button"
              data-testid={`add-file-group-option-${group.group_id}`}
              onClick={() => resolve({ kind: "existing", group })}
              className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-sm transition-colors hover:bg-background/80"
            >
              <span className="flex min-w-0 items-center gap-2">
                <Users className="size-4 shrink-0 text-muted-foreground" />
                <span className="truncate">{group.name}</span>
              </span>
              {typeof group.member_count === "number" && (
                <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                  {group.member_count} 人
                </span>
              )}
            </button>
          ))
        )}
      </div>

      <div className="flex justify-end">
        <button
          type="button"
          onClick={dismiss}
          className="cursor-pointer rounded-xl px-3.5 py-1.5 text-sm text-muted-foreground hover:bg-background/70"
        >
          取消
        </button>
      </div>
    </div>
  );
}
