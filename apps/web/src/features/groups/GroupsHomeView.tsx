"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Loader2,
  Plus,
  Search,
  ShieldAlert,
  Users,
  X,
} from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { CollectionScrollArea } from "@/components/ui/collection-scroll-area";
import { ListPagination } from "@/components/ui/list-pagination";
import { ListRowActionMenu } from "@/components/ui/list-row-action-menu";
import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, type GroupItem, type ProjectItem, groupsApi } from "@/lib/api";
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
  projects = [],
  activeProjectId = null,
  pinnedGroupIds,
  onTogglePin,
  onSelectGroup,
  onCreateGroup,
}: {
  session: AuthSession;
  projects?: ProjectItem[];
  activeProjectId?: string | null;
  pinnedGroupIds: readonly string[];
  onTogglePin: (groupId: string) => void;
  onSelectGroup: (groupId: string) => void;
  onCreateGroup: (context?: { scope?: "personal" | "project" | "organization"; projectId?: string | null }) => void;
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
  const [scopeFilter, setScopeFilter] = useState<string>(
    activeProjectId ? `project:${activeProjectId}` : "all",
  );
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [actionError, setActionError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);
  const restoredScrollRef = useRef(false);

  const selectedProjectFilterId = scopeFilter.startsWith("project:")
    ? scopeFilter.slice("project:".length)
    : null;
  const selectedScopeTypeFilter =
    scopeFilter === "personal" || scopeFilter === "organization" ? scopeFilter : null;

  const {
    data: groups = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: [
      "groups-list-all",
      session.tenantId,
      session.principalId,
      selectedProjectFilterId ?? "all",
      selectedScopeTypeFilter ?? "all",
    ],
    queryFn: () =>
      groupsApi(session).list(true, {
        project_id: selectedProjectFilterId,
        scope: selectedScopeTypeFilter,
      }),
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

  useEffect(() => {
    setPage(1);
  }, [query, filter, scopeFilter, pageSize]);

  useEffect(() => {
    if (!renamingId) return;
    const id = requestAnimationFrame(() => {
      renameInputRef.current?.focus();
      renameInputRef.current?.select();
    });
    return () => cancelAnimationFrame(id);
  }, [renamingId]);

  const totalPages = Math.max(1, Math.ceil(filteredGroups.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const pagedGroups = useMemo(
    () => filteredGroups.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredGroups, safePage, pageSize],
  );

  const handleToggleArchive = async (group: GroupItem) => {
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

  const commitRename = async (group: GroupItem) => {
    const next = draftName.trim();
    setRenamingId(null);
    if (!next || next === group.name) return;
    setMutatingId(group.group_id);
    setActionError(null);
    try {
      await groupsApi(session).update(group.group_id, { name: next });
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId, session.principalId] }),
      ]);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "仅群主或组织管理员可重命名该群聊。"
          : err instanceof Error
            ? err.message
            : "重命名失败，请稍后重试",
      );
    } finally {
      setMutatingId(null);
    }
  };

  return (
    <section
      data-testid="groups-home-view"
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      <div className="shrink-0 px-4 pt-6 sm:px-8 sm:pt-9">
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
              onClick={() =>
                onCreateGroup(
                  selectedProjectFilterId
                    ? { scope: "project", projectId: selectedProjectFilterId }
                    : selectedScopeTypeFilter
                      ? { scope: selectedScopeTypeFilter, projectId: null }
                      : undefined,
                )
              }
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
            >
              <Plus className="size-4" />
              <span>新建群聊</span>
            </button>
          </div>

          {/* Search + Scope/Project Filter + Lightweight Status Filters */}
          <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <div className="relative flex-1 sm:max-w-xs">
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
              <div className="w-40 shrink-0" data-testid="groups-scope-filter">
                <SelectMenu
                  ariaLabel="按作用域或项目筛选群聊"
                  value={scopeFilter}
                  onChange={setScopeFilter}
                  options={[
                    { value: "all", label: "全部范围" },
                    { value: "organization", label: "组织群聊" },
                    { value: "personal", label: "个人群聊" },
                    ...projects.map((p) => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
                  ]}
                />
              </div>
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
        </div>
      </div>

      {/* Scrollable List Body with Top Scroll-Edge Fade */}
      <CollectionScrollArea
        scrollRef={scrollRef}
        maskTestId="groups-scroll-fade-mask"
        scrollTestId="groups-scroll-container"
        ariaLabel="群聊列表"
        viewportClassName="px-4 sm:px-8"
        onScroll={(e) => {
          setListViewMemory(memoryKey, {
            query,
            filter,
            scrollTop: e.currentTarget.scrollTop,
          });
        }}
      >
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
            {pagedGroups.map((group) => {
              const isPinned = pinnedSet.has(group.group_id);
              const isRenaming = renamingId === group.group_id;
              const menuActive = openMenuId === group.group_id;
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
                  onClick={() => {
                    if (!isRenaming) onSelectGroup(group.group_id);
                  }}
                  onKeyDown={(e) => {
                    if (isRenaming) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectGroup(group.group_id);
                    }
                  }}
                  className={`group/row flex cursor-pointer items-center gap-3.5 px-4 py-3.5 transition-colors first:rounded-t-2xl last:rounded-b-2xl focus-visible:bg-foreground/[0.04] focus-visible:outline-none ${
                    menuActive ? "bg-foreground/[0.04]" : "hover:bg-foreground/[0.03]"
                  }`}
                >
                  <img
                    src="/group-dot-avatar.png"
                    alt=""
                    aria-hidden="true"
                    className="size-10 shrink-0 select-none object-contain"
                  />

                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      {isRenaming ? (
                        <input
                          ref={renameInputRef}
                          type="text"
                          aria-label="重命名群聊"
                          value={draftName}
                          onClick={(e) => e.stopPropagation()}
                          onChange={(e) => setDraftName(e.target.value)}
                          onBlur={() => void commitRename(group)}
                          onKeyDown={(e) => {
                            e.stopPropagation();
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void commitRename(group);
                            } else if (e.key === "Escape") {
                              e.preventDefault();
                              setRenamingId(null);
                              setDraftName(group.name);
                            }
                          }}
                          className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-0.5 text-[15px] font-medium text-foreground outline-none focus:border-foreground/40"
                        />
                      ) : (
                        <span className="truncate text-[15px] font-medium text-foreground">
                          {group.name}
                        </span>
                      )}
                      <span
                        data-testid={`group-scope-badge-${group.group_id}`}
                        className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground"
                      >
                        {group.scope === "project"
                          ? `项目 · ${group.project_name || "未命名项目"}`
                          : group.scope === "organization"
                            ? "组织"
                            : "个人"}
                      </span>
                      {(group.linked_project_names?.length ?? 0) > 0 && (
                        <span
                          data-testid={`group-linked-badge-${group.group_id}`}
                          className="shrink-0 rounded-md border border-border/70 px-1.5 py-0.5 text-[10px] text-muted-foreground"
                          title={`关联至项目：${group.linked_project_names!.join("、")}`}
                        >
                          关联 {group.linked_project_names!.slice(0, 2).join("、")}
                          {group.linked_project_names!.length > 2
                            ? ` +${group.linked_project_names!.length - 2}`
                            : ""}
                        </span>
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
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {excerpt}
                      {group.execution_source_summary ? ` · ${group.execution_source_summary}` : ""}
                    </p>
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

                    {!isRenaming && (
                      <ListRowActionMenu
                        itemId={group.group_id}
                        itemName={group.name}
                        itemLabel="群聊"
                        isPinned={isPinned}
                        isArchived={group.archived}
                        disabled={mutatingId === group.group_id}
                        onTogglePin={() => onTogglePin(group.group_id)}
                        onStartRename={() => {
                          setDraftName(group.name);
                          setRenamingId(group.group_id);
                        }}
                        onToggleArchive={() => void handleToggleArchive(group)}
                        onMenuOpenChange={(open) => setOpenMenuId(open ? group.group_id : null)}
                      />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </CollectionScrollArea>

      {!isLoading && !isError && filteredGroups.length > 0 && (
        <div className="shrink-0 px-4 pt-3 pb-4 sm:px-8 sm:pb-6">
          <div className="mx-auto w-full max-w-[900px]">
            <ListPagination
              className="mt-0"
              totalItems={filteredGroups.length}
              page={safePage}
              pageSize={pageSize}
              onPageChange={(nextPage) => {
                setPage(nextPage);
                scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
              }}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                scrollRef.current?.scrollTo({ top: 0 });
              }}
              testId="groups-pagination"
            />
          </div>
        </div>
      )}
    </section>
  );
}
