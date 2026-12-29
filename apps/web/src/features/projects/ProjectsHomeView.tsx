"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpDown,
  FolderKanban,
  MessageSquarePlus,
  Plus,
  Settings2,
  ShieldAlert,
  SlidersHorizontal,
  X,
} from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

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
import {
  type AuthSession,
  type ConversationItem,
  type GroupItem,
  type ProjectItem,
  type WorkflowItem,
  fetchProjects,
  updateProject,
} from "@/lib/api";

type ProjectFilter = "all" | "archived";
type ProjectSort = "name_asc" | "items_desc";

const ROLE_LABELS: Record<NonNullable<ProjectItem["my_role"]>, string> = {
  project_owner: "所有者",
  project_admin: "管理员",
  editor: "编辑者",
  viewer: "只读",
};

function isForbiddenError(err: unknown): boolean {
  if (!err) return false;
  const msg = err instanceof Error ? err.message : String(err);
  return /\b403\b|forbidden|permission|权限/i.test(msg);
}

export function ProjectsHomeView({
  session,
  conversations,
  groups,
  workflows,
  onCreateProject,
  onOpenProject,
  onOpenProjectSettings,
  onNewChatInProject,
  onProjectsChanged,
}: {
  session: AuthSession;
  conversations: ConversationItem[];
  groups: GroupItem[];
  workflows: WorkflowItem[];
  onCreateProject: () => void;
  onOpenProject: (projectId: string) => void;
  onOpenProjectSettings: (projectId: string) => void;
  onNewChatInProject: (projectId: string) => void;
  onProjectsChanged: () => void;
}) {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<ProjectFilter>("all");
  const [sortBy, setSortBy] = useState<ProjectSort>("name_asc");
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [actionError, setActionError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);

  const {
    data: allProjects = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["projects-list-all", session.tenantId, session.principalId, session.workspaceId],
    queryFn: () => fetchProjects(session, true),
  });

  useEffect(() => {
    if (renamingId) {
      renameInputRef.current?.focus();
      renameInputRef.current?.select();
    }
  }, [renamingId]);

  const countsByProject = useMemo(() => {
    const map = new Map<string, { chats: number; groups: number; workflows: number; total: number }>();
    for (const p of allProjects) {
      const chats = conversations.filter(
        (c) =>
          c.project_id === p.project_id &&
          c.manager_kind !== "group_agent" &&
          c.has_messages !== false &&
          !(c.title || "").startsWith("群组 · ") &&
          !(c.title || "").startsWith("工作流 · "),
      ).length;
      const grps = groups.filter(
        (g) => !g.archived && (g.project_id === p.project_id || (g.linked_project_ids ?? []).includes(p.project_id)),
      ).length;
      const wfs = workflows.filter(
        (w) => !w.archived && (w.project_id === p.project_id || (w.linked_project_ids ?? []).includes(p.project_id)),
      ).length;
      map.set(p.project_id, { chats, groups: grps, workflows: wfs, total: chats + grps + wfs });
    }
    return map;
  }, [allProjects, conversations, groups, workflows]);

  const activeCount = useMemo(() => allProjects.filter((p) => !p.archived).length, [allProjects]);
  const archivedCount = useMemo(() => allProjects.filter((p) => p.archived).length, [allProjects]);

  const filteredProjects = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = allProjects.filter((p) => {
      if (filter === "archived") {
        if (!p.archived) return false;
      } else if (p.archived) {
        return false;
      }
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        (p.description || "").toLowerCase().includes(q)
      );
    });
    return [...list].sort((a, b) => {
      if (sortBy === "items_desc") {
        const diff =
          (countsByProject.get(b.project_id)?.total ?? 0) -
          (countsByProject.get(a.project_id)?.total ?? 0);
        if (diff !== 0) return diff;
      }
      return a.name.localeCompare(b.name, "zh-CN");
    });
  }, [allProjects, countsByProject, filter, query, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filteredProjects.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pagedProjects = filteredProjects.slice((safePage - 1) * pageSize, safePage * pageSize);

  const syncProjectQueries = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["projects-list-all"] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
    ]);
    onProjectsChanged();
  };

  const commitRename = async (proj: ProjectItem) => {
    const next = draftName.trim();
    setRenamingId(null);
    if (!next || next === proj.name) return;
    setMutatingId(proj.project_id);
    setActionError(null);
    try {
      await updateProject(session, proj.project_id, { name: next });
      await syncProjectQueries();
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "仅项目所有者、项目管理员或组织管理员可重命名该项目。"
          : err instanceof Error
            ? err.message
            : "重命名失败，请稍后重试",
      );
    } finally {
      setMutatingId(null);
    }
  };

  const handleToggleArchive = async (proj: ProjectItem) => {
    setMutatingId(proj.project_id);
    setActionError(null);
    try {
      await updateProject(session, proj.project_id, { archived: !proj.archived });
      await syncProjectQueries();
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "暂无权限归档或恢复该项目。"
          : err instanceof Error
            ? err.message
            : "更新项目状态失败，请稍后重试",
      );
    } finally {
      setMutatingId(null);
    }
  };

  return (
    <section
      data-testid="projects-home-view"
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      <div className="shrink-0 px-4 pt-6 sm:px-8 sm:pt-9">
        <div className="mx-auto flex w-full max-w-[900px] flex-col">
          <CollectionPageHeader
            title="项目"
            description="以项目聚合关联对话、协作群聊、工作流与共享资料上下文"
            action={
              <button
                type="button"
                data-testid="projects-home-create-btn"
                onClick={onCreateProject}
                className={COLLECTION_PRIMARY_CTA_CLASS}
              >
                <Plus className="size-4" />
                <span>新建项目</span>
              </button>
            }
          />

          <CollectionToolbar
            searchValue={query}
            onSearchChange={(val) => {
              setQuery(val);
              setPage(1);
            }}
            searchPlaceholder="搜索项目名称或说明…"
            searchAriaLabel="搜索项目"
            tabs={[
              { id: "all" as const, label: "全部", count: activeCount },
              { id: "archived" as const, label: "已归档", count: archivedCount },
            ]}
            activeTab={filter}
            onTabChange={(next) => {
              setFilter(next);
              setPage(1);
            }}
            tabListAriaLabel="项目筛选"
            sortControl={
              <div className="w-36 shrink-0" data-testid="projects-sort-select">
                <SelectMenu
                  variant="pill"
                  ariaLabel="排序项目"
                  value={sortBy}
                  onChange={(v) => setSortBy(v as ProjectSort)}
                  options={[
                    { value: "name_asc", label: "名称 A–Z", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "items_desc", label: "关联内容最多", icon: <ArrowUpDown className="size-3.5" /> },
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

      <CollectionScrollArea
        scrollRef={scrollRef}
        maskTestId="projects-scroll-fade-mask"
        scrollTestId="projects-scroll-container"
        ariaLabel="项目列表"
        viewportClassName="px-4 sm:px-8"
      >
        {isLoading ? (
          <CollectionLoadingState label="正在加载项目…" />
        ) : isError ? (
          isForbiddenError(error) ? (
            <CollectionEmptyState
              icon={<ShieldAlert className="size-7" />}
              title="暂无权限查看项目"
              description="请联系空间管理员确认你的成员权限。"
            />
          ) : (
            <CollectionErrorState
              title="无法加载项目列表"
              detail={error instanceof Error ? error.message : "请检查网络连接后重试"}
              onRetry={() => void refetch()}
            />
          )
        ) : filteredProjects.length === 0 ? (
          <CollectionEmptyState
            icon={<FolderKanban className="size-7" />}
            title={
              query.trim()
                ? "未找到匹配的项目"
                : filter === "archived"
                  ? "暂无已归档项目"
                  : "还没有项目"
            }
            description={
              query.trim()
                ? "换个关键词试试，或清空搜索条件。"
                : filter === "all"
                  ? "创建一个项目，把相关对话、群聊、工作流与参考资料统一归集。"
                  : "归档后的项目会保存在此处，随时可以恢复。"
            }
          />
        ) : (
          <CollectionList testId="projects-flat-list">
            {pagedProjects.map((proj) => {
              const isRenaming = renamingId === proj.project_id;
              const menuActive = openMenuId === proj.project_id;
              const counts = countsByProject.get(proj.project_id) ?? {
                chats: 0,
                groups: 0,
                workflows: 0,
                total: 0,
              };
              const roleLabel = proj.my_role ? ROLE_LABELS[proj.my_role] : null;
              const description = proj.description?.trim() || "暂无项目说明";

              return (
                <CollectionRow
                  key={proj.project_id}
                  testId={`project-list-item-${proj.project_id}`}
                  role="button"
                  tabIndex={0}
                  active={menuActive}
                  onClick={() => {
                    if (!isRenaming && !proj.archived) onOpenProject(proj.project_id);
                  }}
                  onKeyDown={(e) => {
                    if (isRenaming || proj.archived) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onOpenProject(proj.project_id);
                    }
                  }}
                  leading={
                    <div className="flex size-9 items-center justify-center rounded-xl border border-border/70 bg-muted/40 text-muted-foreground">
                      <FolderKanban className="size-4" />
                    </div>
                  }
                  trailing={
                    <div className="text-right">
                      <div className="text-xs tabular-nums text-muted-foreground">
                        {counts.groups} 群聊 · {counts.workflows} 工作流 · {counts.chats} 对话
                      </div>
                    </div>
                  }
                  actions={
                    !isRenaming ? (
                      <ListRowActionMenu
                        itemId={proj.project_id}
                        itemName={proj.name}
                        itemLabel="项目"
                        isArchived={Boolean(proj.archived)}
                        disabled={mutatingId === proj.project_id}
                        onStartRename={() => {
                          setDraftName(proj.name);
                          setRenamingId(proj.project_id);
                        }}
                        onToggleArchive={() => void handleToggleArchive(proj)}
                        customActions={[
                          ...(!proj.archived
                            ? [
                                {
                                  id: "project-config",
                                  label: "项目配置",
                                  icon: <SlidersHorizontal className="size-4 shrink-0" />,
                                  onSelect: () => onOpenProject(proj.project_id),
                                },
                                {
                                  id: "project-new-chat",
                                  label: "在项目中新建对话",
                                  icon: <MessageSquarePlus className="size-4 shrink-0" />,
                                  onSelect: () => onNewChatInProject(proj.project_id),
                                },
                              ]
                            : []),
                          {
                            id: "project-settings",
                            label: "成员与权限设置",
                            icon: <Settings2 className="size-4 shrink-0" />,
                            onSelect: () => onOpenProjectSettings(proj.project_id),
                          },
                        ]}
                        onMenuOpenChange={(open) => setOpenMenuId(open ? proj.project_id : null)}
                      />
                    ) : undefined
                  }
                >
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    {isRenaming ? (
                      <input
                        ref={renameInputRef}
                        type="text"
                        aria-label="重命名项目"
                        value={draftName}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => setDraftName(e.target.value)}
                        onBlur={() => void commitRename(proj)}
                        onKeyDown={(e) => {
                          e.stopPropagation();
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void commitRename(proj);
                          } else if (e.key === "Escape") {
                            e.preventDefault();
                            setRenamingId(null);
                            setDraftName(proj.name);
                          }
                        }}
                        className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-0.5 text-[15px] font-medium text-foreground outline-none focus:border-foreground/40"
                      />
                    ) : (
                      <span className="truncate text-[15px] font-medium text-foreground">
                        {proj.name}
                      </span>
                    )}
                    {roleLabel && (
                      <span className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                        {roleLabel}
                      </span>
                    )}
                    {proj.archived && (
                      <span className="shrink-0 rounded-md border border-border/70 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        已归档
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 truncate text-xs text-muted-foreground">{description}</p>
                </CollectionRow>
              );
            })}
          </CollectionList>
        )}
      </CollectionScrollArea>

      {!isLoading && !isError && filteredProjects.length > 0 && (
        <div className="shrink-0 px-4 pt-3 pb-4 sm:px-8 sm:pb-6">
          <div className="mx-auto w-full max-w-[900px]">
            <ListPagination
              className="mt-0"
              totalItems={filteredProjects.length}
              page={safePage}
              pageSize={pageSize}
              onPageChange={(nextPage) => {
                setPage(nextPage);
                scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
              }}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
            />
          </div>
        </div>
      )}
    </section>
  );
}
