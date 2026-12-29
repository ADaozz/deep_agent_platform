"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpDown,
  Columns2,
  Plus,
  ShieldAlert,
  SlidersHorizontal,
  Users,
  X,
} from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { GroupManageModal } from "@/features/groups/GroupManageModal";

import {
  COLLECTION_PRIMARY_CTA_CLASS,
  CollectionEmptyState,
  CollectionErrorState,
  CollectionList,
  CollectionLoadingState,
  CollectionPageHeader,
  CollectionRow,
  CollectionToolbar,
} from "@/components/ui/collection-list";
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
type GroupSort = "activity_desc" | "name_asc";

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
  onOpenGroupInSplit,
  onCreateGroup,
}: {
  session: AuthSession;
  projects?: ProjectItem[];
  activeProjectId?: string | null;
  pinnedGroupIds: readonly string[];
  onTogglePin: (groupId: string) => void;
  onSelectGroup: (groupId: string) => void;
  onOpenGroupInSplit?: (groupId: string) => void;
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
    activeProjectId ? `project:${activeProjectId}` : (initialMemory.secondaryFilter ?? "all"),
  );
  const [sortBy, setSortBy] = useState<GroupSort>(
    initialMemory.sort === "name_asc" ? "name_asc" : "activity_desc",
  );
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [manageTarget, setManageTarget] = useState<GroupItem | null>(null);
  const [page, setPage] = useState(initialMemory.page ?? 1);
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

  // Persist search, filter, sort, page & scroll state for seamless back navigation
  useEffect(() => {
    setListViewMemory(memoryKey, {
      query,
      filter,
      sort: sortBy,
      secondaryFilter: scopeFilter,
      page,
      scrollTop: scrollRef.current?.scrollTop ?? initialMemory.scrollTop,
    });
  }, [memoryKey, query, filter, sortBy, scopeFilter, page, initialMemory.scrollTop]);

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
      if (sortBy === "name_asc") {
        return a.name.localeCompare(b.name, "zh-CN");
      }
      const aTime = new Date(a.last_activity_at || a.updated_at).getTime();
      const bTime = new Date(b.last_activity_at || b.updated_at).getTime();
      return bTime - aTime;
    });
  }, [groups, filter, query, pinnedSet, sortBy]);

  const activeCount = useMemo(() => groups.filter((g) => !g.archived).length, [groups]);
  const pinnedCount = useMemo(
    () => groups.filter((g) => !g.archived && pinnedSet.has(g.group_id)).length,
    [groups, pinnedSet],
  );
  const archivedCount = useMemo(() => groups.filter((g) => g.archived).length, [groups]);

  useEffect(() => {
    setPage(1);
  }, [query, filter, scopeFilter, sortBy, pageSize]);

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
          <CollectionPageHeader
            title="群聊"
            description="与团队成员和多位协作 Agent 在共享上下文中推进任务"
            action={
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
                className={COLLECTION_PRIMARY_CTA_CLASS}
              >
                <Plus className="size-4" />
                <span>新建群聊</span>
              </button>
            }
          />

          <CollectionToolbar
            searchValue={query}
            onSearchChange={setQuery}
            searchPlaceholder="搜索群聊名称或最近消息…"
            searchAriaLabel="搜索群聊"
            filters={
              <div className="w-36 shrink-0 sm:w-40" data-testid="groups-scope-filter">
                <SelectMenu
                  variant="pill"
                  ariaLabel="按作用域或项目筛选群聊"
                  value={scopeFilter}
                  onChange={setScopeFilter}
                  options={[
                    { value: "all", label: "全部范围" },
                    { value: "organization", label: "组织群聊" },
                    { value: "personal", label: "个人群聊" },
                    ...projects.map((p) => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
                  ]}
                  className="w-full"
                />
              </div>
            }
            tabs={[
              { id: "all" as const, label: "全部", count: activeCount },
              { id: "pinned" as const, label: "已置顶", count: pinnedCount },
              { id: "archived" as const, label: "已归档", count: archivedCount },
            ]}
            activeTab={filter}
            onTabChange={setFilter}
            tabListAriaLabel="群聊筛选"
            sortControl={
              <div className="w-32 shrink-0" data-testid="groups-sort-select">
                <SelectMenu
                  variant="pill"
                  ariaLabel="排序群聊"
                  value={sortBy}
                  onChange={(v) => setSortBy(v as GroupSort)}
                  options={[
                    { value: "activity_desc", label: "最近活跃", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "name_asc", label: "名称 A–Z", icon: <ArrowUpDown className="size-3.5" /> },
                  ]}
                  className="w-full"
                />
              </div>
            }
          />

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

      {/* Scrollable Flat Resource List with Top Scroll-Edge Fade */}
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
            sort: sortBy,
            secondaryFilter: scopeFilter,
            page,
            scrollTop: e.currentTarget.scrollTop,
          });
        }}
      >
        {isLoading ? (
          <CollectionLoadingState label="正在加载群聊…" />
        ) : isError ? (
          isForbiddenError(error) ? (
            <CollectionEmptyState
              icon={<ShieldAlert className="size-7" />}
              title="暂无权限查看群聊"
              description="请联系空间管理员确认你的成员权限。"
            />
          ) : (
            <CollectionErrorState
              title="无法加载群聊列表"
              detail={error instanceof Error ? error.message : "请检查网络连接后重试"}
              onRetry={() => void refetch()}
            />
          )
        ) : filteredGroups.length === 0 ? (
          <CollectionEmptyState
            icon={<Users className="size-7" />}
            title={
              query.trim()
                ? "未找到匹配的群聊"
                : filter === "pinned"
                  ? "还没有置顶群聊"
                  : filter === "archived"
                    ? "暂无已归档群聊"
                    : "还没有群聊"
            }
            description={
              query.trim()
                ? "换个关键词试试，或清空搜索条件。"
                : filter === "all"
                  ? "创建一个群聊，邀请团队成员和协作 Agent 共同推进任务。"
                  : "可以在群聊列表悬停操作中随时置顶或归档群聊。"
            }
          />
        ) : (
          <CollectionList testId="groups-flat-list">
            {pagedGroups.map((group) => {
              const isPinned = pinnedSet.has(group.group_id);
              const isRenaming = renamingId === group.group_id;
              const menuActive = openMenuId === group.group_id;
              const agentCount = group.agent_count ?? 0;
              const memberCount = group.member_count ?? 1;
              const activityLabel = formatRelativeActivity(group.last_activity_at || group.updated_at);
              const excerpt = group.last_message_preview
                ? group.last_message_sender
                  ? `${group.last_message_sender}：${group.last_message_preview}`
                  : group.last_message_preview
                : group.description || "暂无消息";

              return (
                <CollectionRow
                  key={group.group_id}
                  testId={`group-list-item-${group.group_id}`}
                  role="button"
                  tabIndex={0}
                  active={menuActive}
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
                  leading={
                    <img
                      src="/group-dot-avatar.png"
                      alt=""
                      aria-hidden="true"
                      className="size-9 select-none object-contain"
                    />
                  }
                  trailing={
                    <div className="text-right">
                      <div className="text-xs text-muted-foreground">
                        {agentCount} Agent · {memberCount} 成员
                      </div>
                      {activityLabel && (
                        <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground/65">
                          {activityLabel}
                        </div>
                      )}
                    </div>
                  }
                  actions={
                    !isRenaming ? (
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
                        customActions={(() => {
                          const items: Array<{ id: string; label: string; icon: React.ReactNode; onSelect: () => void }> = [];
                          if (onOpenGroupInSplit && !group.archived) {
                            items.push({
                              id: "split-open-group",
                              label: "分屏打开",
                              icon: <Columns2 className="size-4 shrink-0" />,
                              onSelect: () => onOpenGroupInSplit(group.group_id),
                            });
                          }
                          if (group.created_by === session.principalId && !group.archived) {
                            items.push({
                              id: "manage-group",
                              label: "管理群聊",
                              icon: <SlidersHorizontal className="size-4 shrink-0" />,
                              onSelect: () => setManageTarget(group),
                            });
                          }
                          return items.length > 0 ? items : undefined;
                        })()}
                        onMenuOpenChange={(open) => setOpenMenuId(open ? group.group_id : null)}
                      />
                    ) : undefined
                  }
                >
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
                  </div>
                  <p className="mt-0.5 truncate text-xs text-muted-foreground">{excerpt}</p>
                </CollectionRow>
              );
            })}
          </CollectionList>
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

      <GroupManageModal
        session={session}
        group={manageTarget}
        onClose={() => setManageTarget(null)}
        onDissolved={() => {
          setManageTarget(null);
          void refetch();
        }}
      />
    </section>
  );
}
