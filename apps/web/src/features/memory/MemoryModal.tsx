"use client";

import { Brain, Check, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import React, { useCallback, useEffect, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, type MemoryItem, memoryApi } from "@/lib/api";

const KIND_LABELS: Record<MemoryItem["kind"], string> = {
  preference: "偏好",
  fact: "事实",
  decision: "决策",
  constraint: "约束",
};

export function MemoryManager({ session }: { session: AuthSession }) {
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [draftKey, setDraftKey] = useState("");
  const [draftContent, setDraftContent] = useState("");
  const [draftKind, setDraftKind] = useState<MemoryItem["kind"]>("preference");
  const [saving, setSaving] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");

  const load = useCallback(
    async (search = "") => {
      setLoading(true);
      setError(null);
      try {
        setItems(await memoryApi(session).list(search));
      } catch {
        setError("加载记忆失败");
      } finally {
        setLoading(false);
      }
    },
    [session],
  );

  useEffect(() => {
    void load("");
  }, [load]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    const content = draftContent.trim();
    if (!content || saving) return;
    const key = draftKey.trim() || `MEM_${Date.now().toString(36).toUpperCase()}`;
    setSaving(true);
    setError(null);
    try {
      await memoryApi(session).upsert({
        scope: "global",
        kind: draftKind,
        memory_key: key,
        content,
      });
      setDraftKey("");
      setDraftContent("");
      await load(query);
    } catch {
      setError("保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleSaveEdit = async (memoryId: string) => {
    const content = editingText.trim();
    if (!content || saving) return;
    setSaving(true);
    setError(null);
    try {
      await memoryApi(session).edit(memoryId, content);
      setEditingId(null);
      setEditingText("");
      await load(query);
    } catch {
      setError("更新失败");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (memoryId: string) => {
    setError(null);
    try {
      await memoryApi(session).remove(memoryId);
      setItems((prev) => prev.filter((item) => item.memory_id !== memoryId));
    } catch {
      setError("删除失败");
    }
  };

  return (
    <div className="space-y-4">
      <form onSubmit={(e) => void handleAdd(e)} className="space-y-2 rounded-xl border border-border/80 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <SelectMenu
            ariaLabel="记忆类型"
            value={draftKind}
            onChange={(val) => setDraftKind(val as MemoryItem["kind"])}
            className="min-w-[84px]"
            options={[
              { value: "preference", label: "偏好" },
              { value: "constraint", label: "约束" },
              { value: "decision", label: "决策" },
              { value: "fact", label: "事实" },
            ]}
          />
          <input
            type="text"
            value={draftKey}
            onChange={(e) => setDraftKey(e.target.value)}
            placeholder="标识（可选，如 C-01）"
            className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-ring"
          />
        </div>
        <div className="flex gap-2">
          <input
            type="text"
            value={draftContent}
            onChange={(e) => setDraftContent(e.target.value)}
            placeholder="添加长期偏好、规范约束或历史决策"
            className="min-w-0 flex-1 rounded-lg border border-border bg-background px-3 py-1.5 text-sm outline-none focus:border-ring"
          />
          <button
            type="submit"
            disabled={saving || !draftContent.trim()}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
          >
            <Plus className="size-3.5" /> 添加
          </button>
        </div>
      </form>

      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          type="text"
          value={query}
          onChange={(e) => {
            const next = e.target.value;
            setQuery(next);
            void load(next);
          }}
          placeholder="筛选记忆"
          className="w-full rounded-xl border border-border bg-background py-1.5 pr-3 pl-8 text-xs outline-none focus:border-ring"
        />
      </div>

      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}

      <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
        {loading ? (
          <p className="py-6 text-center text-xs text-muted-foreground">正在加载…</p>
        ) : items.length === 0 ? (
          <p className="py-6 text-center text-xs text-muted-foreground">暂无记忆</p>
        ) : (
          items.map((item) => (
            <div
              key={item.memory_id}
              className="rounded-xl border border-border/70 bg-muted/30 px-3 py-2.5 text-sm"
            >
              <div className="mb-1 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="rounded bg-muted px-1.5 py-0.5 font-medium text-foreground">
                    {KIND_LABELS[item.kind]}
                  </span>
                  <span>{item.scope === "project" ? "项目" : "全局"}</span>
                  <span className="truncate font-mono">{item.memory_key}</span>
                  <span>v{item.version}</span>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {editingId === item.memory_id ? (
                    <>
                      <button
                        type="button"
                        aria-label="保存修改"
                        onClick={() => void handleSaveEdit(item.memory_id)}
                        className="rounded p-1 hover:bg-muted hover:text-foreground"
                      >
                        <Check className="size-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label="取消修改"
                        onClick={() => setEditingId(null)}
                        className="rounded p-1 hover:bg-muted hover:text-foreground"
                      >
                        <X className="size-3.5" />
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        aria-label="编辑记忆"
                        onClick={() => {
                          setEditingId(item.memory_id);
                          setEditingText(item.content);
                        }}
                        className="rounded p-1 hover:bg-muted hover:text-foreground"
                      >
                        <Pencil className="size-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label="删除记忆"
                        onClick={() => void handleDelete(item.memory_id)}
                        className="rounded p-1 hover:bg-muted hover:text-destructive"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </>
                  )}
                </div>
              </div>
              {editingId === item.memory_id ? (
                <textarea
                  value={editingText}
                  onChange={(e) => setEditingText(e.target.value)}
                  rows={2}
                  className="w-full rounded-lg border border-border bg-background px-2 py-1.5 text-xs outline-none focus:border-ring"
                />
              ) : (
                <p className="whitespace-pre-wrap text-xs leading-relaxed text-foreground [overflow-wrap:anywhere]">
                  {item.content}
                </p>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}

export function MemoryModal({
  session,
}: { session: AuthSession } & ModalComponentProps<void>) {
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 pr-8">
        <Brain className="size-4 text-muted-foreground" />
        <h2 className="text-base font-semibold">长期记忆</h2>
      </div>
      <MemoryManager session={session} />
    </div>
  );
}
