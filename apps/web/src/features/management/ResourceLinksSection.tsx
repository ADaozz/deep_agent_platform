"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, Loader2, Plus, Trash2 } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type LinkableResourceType,
  type ResourceLinkAction,
  resourceLinksApi,
} from "@/lib/api";

export interface LinkableCandidate {
  id: string;
  label: string;
  scopeLabel?: string;
}

const ACTION_OPTIONS: Array<{ value: ResourceLinkAction; label: string }> = [
  { value: "discover", label: "发现 (Discover)" },
  { value: "read", label: "读取 (Read)" },
  { value: "use", label: "调用 (Use)" },
  { value: "edit", label: "编辑 (Edit)" },
];

export function ResourceLinksSection({
  session,
  projectId,
  resourceType,
  candidates,
  canManage,
  showPinnedVersion = false,
  title = "授权引用的跨项目 / 组织资源",
}: {
  session: AuthSession;
  projectId: string;
  resourceType: LinkableResourceType;
  candidates: LinkableCandidate[];
  canManage: boolean;
  showPinnedVersion?: boolean;
  title?: string;
}) {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [selectedResourceId, setSelectedResourceId] = useState("");
  const [selectedActions, setSelectedActions] = useState<ResourceLinkAction[]>(["read", "use"]);
  const [pinnedVersion, setPinnedVersion] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: links = [], isLoading, refetch } = useQuery({
    queryKey: ["resource-links", session.tenantId, projectId, resourceType],
    queryFn: () =>
      resourceLinksApi(session).list({
        target_project_id: projectId,
        resource_type: resourceType,
      }),
  });

  const linkedIds = new Set(links.map((lk) => lk.resource_id));
  const candidateMap = new Map(candidates.map((c) => [c.id, c]));
  const availableCandidates = candidates.filter((c) => !linkedIds.has(c.id));

  const toggleAction = (act: ResourceLinkAction) => {
    setSelectedActions((prev) =>
      prev.includes(act) ? prev.filter((a) => a !== act) : [...prev, act],
    );
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedResourceId || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      await resourceLinksApi(session).create({
        resource_type: resourceType,
        resource_id: selectedResourceId,
        target_project_id: projectId,
        granted_actions: selectedActions,
        pinned_version: showPinnedVersion && pinnedVersion.trim() ? pinnedVersion.trim() : null,
      });
      setAdding(false);
      setSelectedResourceId("");
      setPinnedVersion("");
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["groups-list-all"] }),
        queryClient.invalidateQueries({ queryKey: ["workflows-list-all"] }),
        queryClient.invalidateQueries({ queryKey: ["project-spaces"] }),
      ]);
      setFeedback("已创建授权引用（不复制实体，仅授予勾选的操作权限）");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "创建引用失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (linkId: string) => {
    setBusy(true);
    setFeedback(null);
    try {
      await resourceLinksApi(session).revoke(linkId);
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["groups-list-all"] }),
        queryClient.invalidateQueries({ queryKey: ["workflows-list-all"] }),
        queryClient.invalidateQueries({ queryKey: ["project-spaces"] }),
      ]);
      setFeedback("已撤销资源引用");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "撤销引用失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-testid={`resource-links-${resourceType}`}
      className="space-y-2.5 border-t border-border/70 pt-3.5"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <Link2 className="size-3.5" />
          <span>{title}</span>
          <span className="text-[11px] text-muted-foreground/70">({links.length})</span>
        </div>
        {canManage && availableCandidates.length > 0 && (
          <button
            type="button"
            onClick={() => setAdding((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
          >
            <Plus className="size-3" />
            {adding ? "取消" : "引用资源"}
          </button>
        )}
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {adding && canManage && (
        <form onSubmit={handleCreate} className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <SelectMenu
            ariaLabel="选择待引用资源"
            value={selectedResourceId}
            onChange={setSelectedResourceId}
            options={[
              { value: "", label: "选择同组织内的已有资源…" },
              ...availableCandidates.map((c) => ({
                value: c.id,
                label: c.scopeLabel ? `${c.label} (${c.scopeLabel})` : c.label,
              })),
            ]}
          />
          <div className="space-y-1">
            <div className="text-[11px] text-muted-foreground">
              显式授予操作权限（未勾选时仅建立引用关系，不授予访问权限；凭证 Reveal 永不透传）
            </div>
            <div className="flex flex-wrap gap-1.5">
              {ACTION_OPTIONS.map((opt) => {
                const active = selectedActions.includes(opt.value);
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleAction(opt.value)}
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                      active
                        ? "border-foreground/40 bg-foreground text-background"
                        : "border-border text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>
          {showPinnedVersion && (
            <input
              value={pinnedVersion}
              onChange={(e) => setPinnedVersion(e.target.value)}
              placeholder="锁定版本 SHA（可选，留空跟随最新）"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          )}
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy || !selectedResourceId}
              className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
            >
              {busy && <Loader2 className="size-3 animate-spin" />}
              确认引用
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="text-xs text-muted-foreground">加载引用关系…</div>
      ) : links.length === 0 ? (
        <div className="text-xs text-muted-foreground/80">暂无跨作用域引用</div>
      ) : (
        <div className="space-y-1.5">
          {links.map((lk) => {
            const info = candidateMap.get(lk.resource_id);
            return (
              <div
                key={lk.link_id}
                className="flex items-center justify-between gap-2 rounded-xl border border-border/70 px-3 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate font-medium text-foreground">
                      {info?.label ?? lk.resource_id}
                    </span>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      来源：
                      {info?.scopeLabel ??
                        (lk.source_project_id || lk.source_scope_type === "project"
                          ? "其他项目"
                          : lk.source_scope_type === "organization"
                            ? "组织"
                            : "个人")}
                    </span>
                    {lk.pinned_version && (
                      <span className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                        @{lk.pinned_version.slice(0, 8)}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {lk.granted_actions.length === 0 ? (
                      <span className="text-[10px] text-amber-600 dark:text-amber-400">
                        仅引用（未授权访问）
                      </span>
                    ) : (
                      lk.granted_actions.map((act) => (
                        <span
                          key={act}
                          className="rounded border border-border/80 px-1.5 py-0.5 text-[10px] uppercase text-muted-foreground"
                        >
                          {act}
                        </span>
                      ))
                    )}
                  </div>
                </div>
                {canManage && (
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={`撤销引用 ${info?.label ?? lk.resource_id}`}
                    onClick={() => void handleRevoke(lk.link_id)}
                    className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive disabled:opacity-40"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
