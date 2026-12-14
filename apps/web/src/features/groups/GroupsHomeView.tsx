"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Archive,
  ArchiveRestore,
  Loader2,
  Pin,
  PinOff,
  Plus,
  Search,
  ShieldAlert,
  Users,
  X,
} from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { type AuthSession, type GroupItem, groupsApi } from "@/lib/api";
import {
  formatRelativeActivity,
  getListViewMemory,
  setListViewMemory,
} from "@/lib/navigation";

type GroupFilter = "all" | "pinned" | "archived";

function isForbiddenError(err: unknown): boolean {
  if (!err) return false;
  const msg = err instanceof Error ? err.message : String(err);
  return /\b403\b|forbidden|permission|权限/i.test(msg);
}

export function GroupsHomeView({
  session,
  pinnedGroupIds,
  onTogglePin,
  onSelectGroup,
  onCreateGroup,
}: {
  session: AuthSession;
  pinnedGroupIds: readonly string[];
  onTogglePin: (groupId: string) => void;
  onSelectGroup: (groupId: string) => void;
  onCreateGroup: () => void;
}) {
  const queryClient = useQueryClient();
  const memoryKey = `groups:${session.tenantId}:${session.principalId}`;
  const initialMemory = useMemo(() => getListViewMemory(memoryKey, "all"), [memoryKey]);

  const [query, setQuery] = useState(initialMemory.query);
  const [filter, setFilter] = useState<GroupFilter>(
    initialMemory.filter === "pinned" || initialMemory.filter === "archived"
      ? initialMemory.filter
      : "all",
  );
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const restoredScrollRef = useRef(false);

  const {
    data: groups = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["groups-list-all", session.tenantId, session.principalId],
    queryFn: () => groupsApi(session).list(true),
    refetchInterval: 8000,
  });

  // Restore scroll position once after data paints
  useLayoutEffect(() => {
    if (restoredScrollRef.current || isLoading) return;
    restoredScrollRef.current = true;
    const el = scrollRef.current;
    if (el && initialMemory.scrollTop > 0) {
      el.scrollTop = initialMemory.scrollTop;
    }
  }, [isLoading, initialMemory.scrollTop]);

  // Persist search, filter & scroll state for seamless back navigation
  useEffect(() => {
    setListViewMemory(memoryKey, {
      query,
      filter,
      scrollTop: scrollRef.current?.scrollTop ?? initialMemory.scrollTop,
    });
  }, [memoryKey, query, filter, initialMemory.scrollTop]);

  const pinnedSet = useMemo(() => new Set(pinnedGroupIds), [pinnedGroupIds]);

  const filteredGroups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = groups.filter((g) => {
      if (filter === "archived") {
        if (!g.archived) return false;
      } else if (filter === "pinned") {
        if (g.archived || !pinnedSet.has(g.group_id)) return false;
      } else {
        if (g.archived) return false;
      }
      if (!q) return true;
      const haystack = `${g.name} ${g.description || ""} ${g.last_message_preview || ""}`.toLowerCase();
      return haystack.includes(q);
    });

    return [...list].sort((a, b) => {
      if (filter !== "archived") {
        const aPin = pinnedSet.has(a.group_id) ? 1 : 0;
        const bPin = pinnedSet.has(b.group_id) ? 1 : 0;
        if (aPin !== bPin) return bPin - aPin;
      }
      const aTime = new Date(a.last_activity_at || a.updated_at).getTime();
      const bTime = new Date(b.last_activity_at || b.updated_at).getTime();
      return bTime - aTime;
    });
  }, [groups, filter, query, pinnedSet]);

  const activeCount = useMemo(() => groups.filter((g) => !g.archived).length, [groups]);
  const pinnedCount = useMemo(
    () => groups.filter((g) => !g.archived && pinnedSet.has(g.group_id)).length,
    [groups, pinnedSet],
  );
  const archivedCount = useMemo(() => groups.filter((g) => g.archived).length, [groups]);

  const handleToggleArchive = async (e: React.MouseEvent, group: GroupItem) => {
    e.stopPropagation();
    if (mutatingId) return;
    setMutatingId(group.group_id);
    setActionError(null);
    try {
      await groupsApi(session).update(group.group_id, { archived: !group.archived });
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId, session.principalId] }),
      ]);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "仅群主或组织管理员可归档/恢复该群聊。"
          : err instanceof Error
            ? err.message
            : "操作失败，请稍后重试",
      );
    } finally {
      setMutatingId(null);
    }
  };

  return (
    <section
      ref={scrollRef}
      data-testid="groups-home-view"
      onScroll={(e) => {
        setListViewMemory(memoryKey, {
          query,
          filter,
          scrollTop: e.currentTarget.scrollTop,
        });
      }}
      className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6 sm:px-8 sm:py-9"
    >
      <div className="mx-auto flex w-full max-w-[900px] flex-col">
        {/* Header: Title + Single Primary Action */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-foreground">群聊</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              与团队成员和多位协作 Agent 在共享上下文中推进任务
            </p>
          </div>
          <button
            type="button"
            data-testid="groups-home-create-btn"
            onClick={onCreateGroup}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
          >
            <Plus className="size-4" />
            <span>新建群聊</span>
          </button>
        </div>

        {/* Search + Lightweight Filters */}
        <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative flex-1 sm:max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground/70" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索群聊名称或最近消息…"
              aria-label="搜索群聊"
              className="h-9 w-full rounded-full border border-border/80 bg-background/80 pl-9 pr-8 text-sm text-foreground placeholder:text-muted-foreground/70 focus:border-foreground/30 focus:outline-none"
            />
            {query && (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => setQuery("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>

          <div className="flex items-center gap-1 text-xs" role="tablist" aria-label="群聊筛选">
            {(
              [
                { id: "all", label: `全部${activeCount > 0 ? ` (${activeCount})` : ""}` },
                { id: "pinned", label: `已置顶${pinnedCount > 0 ? ` (${pinnedCount})` : ""}` },
                { id: "archived", label: `已归档${archivedCount > 0 ? ` (${archivedCount})` : ""}` },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={filter === tab.id}
                onClick={() => setFilter(tab.id)}
                className={`cursor-pointer rounded-full px-3 py-1.5 font-medium transition-colors ${
                  filter === tab.id
                    ? "bg-foreground/10 text-foreground"
                    : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        {actionError && (
          <div
            role="alert"
            className="mt-4 flex items-center justify-between gap-2 rounded-xl border border-rose-500/25 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-700 dark:text-rose-300"
          >
            <span>{actionError}</span>
            <button type="button" onClick={() => setActionError(null)} aria-label="关闭提示">
              <X className="size-3.5" />
            </button>
          </div>
        )}

        {/* List Body */}
        <div className="mt-5">
          {isLoading ? (
            <div className="flex items-center justify-center gap-2 py-20 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              <span>正在加载群聊…</span>
            </div>
          ) : isError ? (
            <div
              role="alert"
              className="flex flex-col items-center justify-center rounded-2xl border border-border/70 bg-background/60 px-6 py-16 text-center"
            >
              {isForbiddenError(error) ? (
                <>
                  <ShieldAlert className="size-7 text-muted-foreground/70" />
                  <p className="mt-3 text-sm font-medium text-foreground">暂无权限查看群聊</p>
                  <p className="mt-1 text-xs text-muted-foreground">请联系空间管理员确认你的成员权限。</p>
                </>
              ) : (
                <>
                  <AlertCircle className="size-7 text-rose-500/80" />
                  <p className="mt-3 text-sm font-medium text-foreground">无法加载群聊列表</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {error instanceof Error ? error.message : "请检查网络连接后重试"}
                  </p>
                  <button
                    type="button"
                    onClick={() => void refetch()}
                    className="mt-4 rounded-full border border-border bg-background px-3.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
                  >
                    重试
                  </button>
                </>
              )}
            </div>
          ) : filteredGroups.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-border/80 bg-background/40 px-6 py-16 text-center">
              <Users className="size-7 text-muted-foreground/50" />
              <p className="mt-3 text-sm font-medium text-foreground">
                {query.trim()
                  ? "未找到匹配的群聊"
                  : filter === "pinned"
                    ? "还没有置顶群聊"
                    : filter === "archived"
                      ? "暂无已归档群聊"
                      : "还没有群聊"}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {query.trim()
                  ? "换个关键词试试，或清空搜索条件。"
                  : filter === "all"
                    ? "创建一个群聊，邀请团队成员和协作 Agent 共同推进任务。"
                    : "可以在群聊列表悬停操作中随时置顶或归档群聊。"}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-border/60 rounded-2xl border border-border/70 bg-background/70">
              {filteredGroups.map((group) => {
                const isPinned = pinnedSet.has(group.group_id);
                const agentCount = group.agent_count ?? 0;
                const memberCount = group.member_count ?? 1;
                const runningCount = group.running_agent_count ?? 0;
                const waitingCount = group.waiting_action_count ?? 0;
                const activityLabel = formatRelativeActivity(group.last_activity_at || group.updated_at);
                const excerpt = group.last_message_preview
                  ? group.last_message_sender
                    ? `${group.last_message_sender}：${group.last_message_preview}`
                    : group.last_message_preview
                  : group.description || "暂无消息";

                return (
                  <div
                    key={group.group_id}
                    data-testid={`group-list-item-${group.group_id}`}
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectGroup(group.group_id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectGroup(group.group_id);
                      }
                    }}
                    className="group/row flex cursor-pointer items-center gap-3.5 px-4 py-3.5 transition-colors first:rounded-t-2xl last:rounded-b-2xl hover:bg-foreground/[0.03] focus-visible:bg-foreground/[0.04] focus-visible:outline-none"
                  >
                    <img
                      src="/group-dot-avatar.png"
                      alt=""
                      aria-hidden="true"
                      className="size-10 shrink-0 select-none object-contain"
                    />

                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[15px] font-medium text-foreground">
                          {group.name}
                        </span>
                        {isPinned && !group.archived && (
                          <Pin
                            aria-label="已置顶"
                            className="size-3 shrink-0 text-muted-foreground/70"
                          />
                        )}
                        {runningCount > 0 && (
                          <span className="inline-flex shrink-0 items-center gap-1 text-xs text-sky-600 dark:text-sky-400">
                            <Loader2 className="size-3 animate-spin" />
                            <span>
                              {waitingCount > 0
                                ? `${waitingCount} 项待确认`
                                : `${runningCount} 个 Agent 执行中`}
                            </span>
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">{excerpt}</p>
                    </div>

                    <div className="flex shrink-0 items-center gap-3">
                      <div className="hidden text-right sm:block">
                        <div className="text-xs text-muted-foreground">
                          {agentCount} Agent · {memberCount} 成员
                        </div>
                        {activityLabel && (
                          <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground/65">
                            {activityLabel}
                          </div>
                        )}
                      </div>

                      {/* Lightweight hover/focus actions: Pin & Archive */}
                      <div className="flex items-center gap-0.5 opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-within/row:opacity-100">
                        {!group.archived && (
                          <button
                            type="button"
                            title={isPinned ? "取消置顶" : "置顶群聊"}
                            aria-label={isPinned ? `取消置顶 ${group.name}` : `置顶 ${group.name}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onTogglePin(group.group_id);
                            }}
                            className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
                          >
                            {isPinned ? <PinOff className="size-3.5" /> : <Pin className="size-3.5" />}
                          </button>
                        )}
                        <button
                          type="button"
                          title={group.archived ? "恢复群聊" : "归档群聊"}
                          aria-label={group.archived ? `恢复 ${group.name}` : `归档 ${group.name}`}
                          disabled={mutatingId === group.group_id}
                          onClick={(e) => void handleToggleArchive(e, group)}
                          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40"
                        >
                          {group.archived ? (
                            <ArchiveRestore className="size-3.5" />
                          ) : (
                            <Archive className="size-3.5" />
                          )}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
