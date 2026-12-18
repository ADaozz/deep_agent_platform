"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpDown,
  Clock,
  Loader2,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Workflow,
  X,
} from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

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
  type ProjectItem,
  type WorkflowDSL,
  type WorkflowItem,
  workflowsApi,
} from "@/lib/api";
import {
  formatRelativeActivity,
  getListViewMemory,
  setListViewMemory,
} from "@/lib/navigation";
import { workflowStatusMeta } from "./workflowRunStatus";
import { WorkflowExecutionSettingsModal } from "./WorkflowExecutionSettingsModal";

type WorkflowFilter = "all" | "active" | "published" | "draft" | "archived";
type WorkflowSort = "updated_desc" | "name_asc";

function isForbiddenError(err: unknown): boolean {
  if (!err) return false;
  const msg = err instanceof Error ? err.message : String(err);
  return /\b403\b|forbidden|permission|权限/i.test(msg);
}

function buildStarterWorkflowDsl(name: string, description: string): WorkflowDSL {
  return {
    schema_version: "1.0",
    name,
    description,
    nodes: [
      { id: "n_input", type: "input", title: "输入" },
      {
        id: "n_llm",
        type: "llm",
        title: "LLM 处理",
        instruction: description || "根据输入完成自动化任务并输出清晰结果。",
      },
      { id: "n_output", type: "output", title: "成果输出", artifact_type: "markdown" },
    ],
    edges: [
      { source: "n_input", target: "n_llm" },
      { source: "n_llm", target: "n_output" },
    ],
  };
}

function deriveDefinitionStatus(wf: WorkflowItem): "draft" | "published" | "archived" {
  if (wf.definition_status) return wf.definition_status;
  if (wf.archived) return "archived";
  return wf.published_version_id ? "published" : "draft";
}

function formatScheduleBrief(wf: WorkflowItem): string {
  const status = wf.schedule_status ?? "none";
  if (status === "active") {
    if (wf.next_run_at) {
      const d = new Date(wf.next_run_at);
      if (!Number.isNaN(d.getTime())) {
        const pad = (n: number) => String(n).padStart(2, "0");
        return `定时运行 · 下次 ${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
      }
    }
    return wf.cron_expr ? `定时运行 · ${wf.cron_expr}` : "定时运行";
  }
  if (status === "paused") {
    return wf.cron_expr ? `定时已暂停 · ${wf.cron_expr}` : "定时已暂停";
  }
  return "手动触发";
}

export function WorkflowsHomeView({
  session,
  projects = [],
  activeProjectId = null,
  pinnedWorkflowIds,
  onTogglePin,
  onSelectWorkflow,
}: {
  session: AuthSession;
  projects?: ProjectItem[];
  activeProjectId?: string | null;
  pinnedWorkflowIds: readonly string[];
  onTogglePin: (workflowId: string) => void;
  onSelectWorkflow: (workflowId: string, options?: { initialPrompt?: string }) => void;
}) {
  const queryClient = useQueryClient();
  const memoryKey = `workflows:${session.tenantId}:${session.principalId}`;
  const initialMemory = useMemo(() => getListViewMemory(memoryKey, "all"), [memoryKey]);

  const [query, setQuery] = useState(initialMemory.query);
  const [filter, setFilter] = useState<WorkflowFilter>(
    initialMemory.filter === "active" ||
      initialMemory.filter === "published" ||
      initialMemory.filter === "draft" ||
      initialMemory.filter === "archived"
      ? initialMemory.filter
      : "all",
  );
  const [scopeFilter, setScopeFilter] = useState<string>(
    activeProjectId ? `project:${activeProjectId}` : (initialMemory.secondaryFilter ?? "all"),
  );
  const [sortBy, setSortBy] = useState<WorkflowSort>(
    initialMemory.sort === "name_asc" ? "name_asc" : "updated_desc",
  );
  const [creating, setCreating] = useState(false);
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [scheduleTarget, setScheduleTarget] = useState<WorkflowItem | null>(null);
  const [page, setPage] = useState(initialMemory.page ?? 1);
  const [pageSize, setPageSize] = useState(10);
  const [actionError, setActionError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);
  const restoredScrollRef = useRef(false);

  const selectedProjectFilterId = scopeFilter.startsWith("project:")
    ? scopeFilter.slice("project:".length)
    : null;
  const selectedVisibilityFilter =
    scopeFilter === "personal" || scopeFilter === "tenant" ? scopeFilter : null;

  const {
    data: workflows = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: [
      "workflows-list-all",
      session.tenantId,
      session.principalId,
      session.workspaceId,
      selectedProjectFilterId ?? "all",
      selectedVisibilityFilter ?? "all",
    ],
    queryFn: () =>
      workflowsApi(session).list(true, {
        project_id: selectedProjectFilterId,
        visibility: selectedVisibilityFilter,
      }),
    refetchInterval: 8000,
  });

  useLayoutEffect(() => {
    if (restoredScrollRef.current || isLoading) return;
    restoredScrollRef.current = true;
    const el = scrollRef.current;
    if (el && initialMemory.scrollTop > 0) {
      el.scrollTop = initialMemory.scrollTop;
    }
  }, [isLoading, initialMemory.scrollTop]);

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

  const pinnedSet = useMemo(() => new Set(pinnedWorkflowIds), [pinnedWorkflowIds]);

  const counts = useMemo(() => {
    let all = 0;
    let active = 0;
    let published = 0;
    let draft = 0;
    let archived = 0;
    for (const wf of workflows) {
      const defStatus = deriveDefinitionStatus(wf);
      if (defStatus === "archived") {
        archived += 1;
        continue;
      }
      all += 1;
      if (defStatus === "published") published += 1;
      else draft += 1;
      if ((wf.active_run_count ?? 0) > 0 || (wf.waiting_human_count ?? 0) > 0) {
        active += 1;
      }
    }
    return { all, active, published, draft, archived };
  }, [workflows]);

  const filteredWorkflows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = workflows.filter((wf) => {
      const defStatus = deriveDefinitionStatus(wf);
      if (filter === "archived") {
        if (defStatus !== "archived") return false;
      } else {
        if (defStatus === "archived") return false;
        if (filter === "published" && defStatus !== "published") return false;
        if (filter === "draft" && defStatus !== "draft") return false;
        if (filter === "active" && (wf.active_run_count ?? 0) === 0 && (wf.waiting_human_count ?? 0) === 0) {
          return false;
        }
      }
      if (!q) return true;
      return `${wf.name} ${wf.description || ""}`.toLowerCase().includes(q);
    });

    return [...list].sort((a, b) => {
      if (filter !== "archived") {
        const aPin = pinnedSet.has(a.workflow_id) ? 1 : 0;
        const bPin = pinnedSet.has(b.workflow_id) ? 1 : 0;
        if (aPin !== bPin) return bPin - aPin;
        const aActive = (a.waiting_human_count ?? 0) > 0 || (a.active_run_count ?? 0) > 0 ? 1 : 0;
        const bActive = (b.waiting_human_count ?? 0) > 0 || (b.active_run_count ?? 0) > 0 ? 1 : 0;
        if (aActive !== bActive) return bActive - aActive;
      }
      if (sortBy === "name_asc") {
        return a.name.localeCompare(b.name, "zh-CN");
      }
      return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
    });
  }, [workflows, filter, query, pinnedSet, sortBy]);

  const handleCreateWorkflow = async (naturalDescription?: string) => {
    if (creating) return;
    setCreating(true);
    setActionError(null);
    const cleanPrompt = (naturalDescription ?? "").trim();
    const title = cleanPrompt
      ? cleanPrompt.replace(/\s+/g, " ").slice(0, 22) + (cleanPrompt.length > 22 ? "…" : "")
      : `新建工作流 ${new Date().getMonth() + 1}/${new Date().getDate()}`;
    try {
      const inheritedProjectId = selectedProjectFilterId ?? activeProjectId ?? null;
      const inheritedVisibility: "personal" | "project" | "tenant" =
        selectedVisibilityFilter ?? (inheritedProjectId ? "project" : "personal");
      const created = await workflowsApi(session).create({
        visibility: inheritedVisibility,
        project_id: inheritedVisibility === "project" ? inheritedProjectId : null,
        dsl: buildStarterWorkflowDsl(title, cleanPrompt || "通过自然语言描述节点，自动构建可执行工作流"),
      });
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
      ]);
      onSelectWorkflow(created.workflow_id, cleanPrompt ? { initialPrompt: cleanPrompt } : undefined);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "当前空间无权创建工作流。"
          : err instanceof Error
            ? err.message
            : "创建工作流失败，请稍后重试",
      );
    } finally {
      setCreating(false);
    }
  };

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

  const totalPages = Math.max(1, Math.ceil(filteredWorkflows.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const pagedWorkflows = useMemo(
    () => filteredWorkflows.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredWorkflows, safePage, pageSize],
  );

  const handleToggleArchive = async (wf: WorkflowItem) => {
    if (mutatingId) return;
    setMutatingId(wf.workflow_id);
    setActionError(null);
    try {
      await workflowsApi(session).archive(wf.workflow_id, !wf.archived);
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
      ]);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "仅工作流创建者或管理员可归档/恢复该工作流。"
          : err instanceof Error
            ? err.message
            : "操作失败，请稍后重试",
      );
    } finally {
      setMutatingId(null);
    }
  };

  const commitRename = async (wf: WorkflowItem) => {
    const next = draftName.trim();
    setRenamingId(null);
    if (!next || next === wf.name) return;
    setMutatingId(wf.workflow_id);
    setActionError(null);
    try {
      await workflowsApi(session).patchDraft(wf.workflow_id, [{ op: "set_metadata", name: next }]);
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
      ]);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "仅工作流创建者或管理员可重命名该工作流。"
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
      data-testid="workflows-home-view"
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      <div className="shrink-0 px-4 pt-6 sm:px-8 sm:pt-9">
        <div className="mx-auto flex w-full max-w-[900px] flex-col">
          <CollectionPageHeader
            title="工作流"
            description="用自然语言描述目标与节点，沉淀为可试运行、可定时调度的自动化流程"
            action={
              <button
                type="button"
                data-testid="workflows-home-create-btn"
                disabled={creating}
                onClick={() => void handleCreateWorkflow()}
                className={COLLECTION_PRIMARY_CTA_CLASS}
              >
                {creating ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                <span>新建工作流</span>
              </button>
            }
          />

          <CollectionToolbar
            searchValue={query}
            onSearchChange={setQuery}
            searchPlaceholder="搜索工作流名称或描述…"
            searchAriaLabel="搜索工作流"
            filters={
              <div className="w-36 shrink-0 sm:w-40" data-testid="workflows-scope-filter">
                <SelectMenu
                  variant="pill"
                  ariaLabel="按作用域或项目筛选工作流"
                  value={scopeFilter}
                  onChange={setScopeFilter}
                  options={[
                    { value: "all", label: "全部范围" },
                    { value: "tenant", label: "组织工作流" },
                    { value: "personal", label: "个人工作流" },
                    ...projects.map((p) => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
                  ]}
                  className="w-full"
                />
              </div>
            }
            tabs={[
              { id: "all" as const, label: "全部", count: counts.all },
              { id: "active" as const, label: "进行中", count: counts.active },
              { id: "published" as const, label: "已发布", count: counts.published },
              { id: "draft" as const, label: "草稿", count: counts.draft },
              { id: "archived" as const, label: "已归档", count: counts.archived },
            ]}
            activeTab={filter}
            onTabChange={setFilter}
            tabListAriaLabel="工作流筛选"
            sortControl={
              <div className="w-32 shrink-0" data-testid="workflows-sort-select">
                <SelectMenu
                  variant="pill"
                  ariaLabel="排序工作流"
                  value={sortBy}
                  onChange={(v) => setSortBy(v as WorkflowSort)}
                  options={[
                    { value: "updated_desc", label: "最近更新", icon: <ArrowUpDown className="size-3.5" /> },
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
        maskTestId="workflows-scroll-fade-mask"
        scrollTestId="workflows-scroll-container"
        ariaLabel="工作流列表"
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
          <CollectionLoadingState label="正在加载工作流…" />
        ) : isError ? (
          isForbiddenError(error) ? (
            <CollectionEmptyState
              icon={<ShieldAlert className="size-7" />}
              title="暂无权限查看工作流"
              description="请确认当前空间权限后重试。"
            />
          ) : (
            <CollectionErrorState
              title="无法加载工作流列表"
              detail={error instanceof Error ? error.message : "请检查网络连接后重试"}
              onRetry={() => void refetch()}
            />
          )
        ) : filteredWorkflows.length === 0 ? (
          <CollectionEmptyState
            icon={<Workflow className="size-7" />}
            title={
              query.trim()
                ? "未找到匹配的工作流"
                : filter === "active"
                  ? "当前没有运行中或待处理的工作流"
                  : filter === "published"
                    ? "暂无已发布工作流"
                    : filter === "draft"
                      ? "暂无工作流草稿"
                      : filter === "archived"
                        ? "暂无已归档工作流"
                        : "还没有工作流"
            }
            description={
              query.trim()
                ? "尝试更换关键词或切换筛选条件。"
                : "点击「新建工作流」，在画布中通过自然语言即可生成并调试。"
            }
          />
        ) : (
          <CollectionList testId="workflows-flat-list">
            {pagedWorkflows.map((wf) => {
              const isPinned = pinnedSet.has(wf.workflow_id);
              const isRenaming = renamingId === wf.workflow_id;
              const menuActive = openMenuId === wf.workflow_id;
              const defStatus = deriveDefinitionStatus(wf);
              const nodeCount = wf.node_count ?? (wf.draft_dsl?.nodes?.length ?? 0);
              const scheduleBrief = formatScheduleBrief(wf);
              const waitingCount = wf.waiting_human_count ?? 0;
              const activeCount = wf.active_run_count ?? 0;
              const latestRunInfo = wf.latest_run_status ? workflowStatusMeta(wf.latest_run_status) : null;
              const latestRunTime = formatRelativeActivity(wf.latest_run_at);

              return (
                <CollectionRow
                  key={wf.workflow_id}
                  testId={`workflow-list-item-${wf.workflow_id}`}
                  data-definition-status={defStatus}
                  data-schedule-status={wf.schedule_status ?? "none"}
                  data-latest-run-status={wf.latest_run_status ?? "none"}
                  role="button"
                  tabIndex={0}
                  active={menuActive}
                  onClick={() => {
                    if (!isRenaming) onSelectWorkflow(wf.workflow_id);
                  }}
                  onKeyDown={(e) => {
                    if (isRenaming) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectWorkflow(wf.workflow_id);
                    }
                  }}
                  leading={
                    <div className="flex size-9 items-center justify-center rounded-xl bg-foreground/[0.05] text-foreground/75">
                      <Workflow className="size-4" />
                    </div>
                  }
                  actions={
                    !isRenaming ? (
                      <ListRowActionMenu
                        itemId={wf.workflow_id}
                        itemName={wf.name}
                        itemLabel="工作流"
                        isPinned={isPinned}
                        isArchived={wf.archived}
                        disabled={mutatingId === wf.workflow_id}
                        onTogglePin={() => onTogglePin(wf.workflow_id)}
                        onStartRename={() => {
                          setDraftName(wf.name);
                          setRenamingId(wf.workflow_id);
                        }}
                        onToggleArchive={() => void handleToggleArchive(wf)}
                        customActions={
                          !wf.archived
                            ? [
                                {
                                  id: "execution-settings",
                                  label: "执行设置",
                                  icon: <Clock className="size-4 shrink-0" />,
                                  onSelect: () => setScheduleTarget(wf),
                                },
                              ]
                            : undefined
                        }
                        onMenuOpenChange={(open) => setOpenMenuId(open ? wf.workflow_id : null)}
                      />
                    ) : undefined
                  }
                >
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    {isRenaming ? (
                      <input
                        ref={renameInputRef}
                        type="text"
                        aria-label="重命名工作流"
                        value={draftName}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => setDraftName(e.target.value)}
                        onBlur={() => void commitRename(wf)}
                        onKeyDown={(e) => {
                          e.stopPropagation();
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void commitRename(wf);
                          } else if (e.key === "Escape") {
                            e.preventDefault();
                            setRenamingId(null);
                            setDraftName(wf.name);
                          }
                        }}
                        className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-0.5 text-[15px] font-medium text-foreground outline-none focus:border-foreground/40"
                      />
                    ) : (
                      <span className="truncate text-[15px] font-medium text-foreground">{wf.name}</span>
                    )}
                    <span
                      data-testid={`workflow-scope-badge-${wf.workflow_id}`}
                      className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground"
                    >
                      {wf.visibility === "project"
                        ? `项目 · ${wf.project_name || "未命名项目"}`
                        : wf.visibility === "tenant"
                          ? "组织"
                          : "个人"}
                    </span>
                    {(wf.linked_project_names?.length ?? 0) > 0 && (
                      <span
                        data-testid={`workflow-linked-badge-${wf.workflow_id}`}
                        className="shrink-0 rounded-md border border-border/70 px-1.5 py-0.5 text-[10px] text-muted-foreground"
                        title={`关联至项目：${wf.linked_project_names!.join("、")}`}
                      >
                        关联 {wf.linked_project_names!.slice(0, 2).join("、")}
                        {wf.linked_project_names!.length > 2
                          ? ` +${wf.linked_project_names!.length - 2}`
                          : ""}
                      </span>
                    )}
                    {defStatus === "published" ? (
                      <>
                        <span
                          data-testid={`workflow-status-badge-${wf.workflow_id}`}
                          className="shrink-0 rounded-md bg-emerald-500/10 px-1.5 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                        >
                          已发布
                        </span>
                        <span
                          data-testid={`workflow-version-badge-${wf.workflow_id}`}
                          className="shrink-0 rounded-md border border-border/75 bg-foreground/[0.04] px-1.5 py-0.5 font-mono text-[10.5px] font-medium tabular-nums text-foreground/80"
                        >
                          v{wf.latest_version_num}
                        </span>
                      </>
                    ) : (
                      <span
                        data-testid={`workflow-status-badge-${wf.workflow_id}`}
                        className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[10.5px] font-medium text-muted-foreground"
                      >
                        {defStatus === "archived" ? "已归档" : "草稿"}
                      </span>
                    )}
                    {waitingCount > 0 ? (
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-amber-600 dark:text-amber-400">
                        <ShieldCheck className="size-3.5" />
                        <span>等待人工处理</span>
                      </span>
                    ) : activeCount > 0 ? (
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 dark:text-indigo-400">
                        <Loader2 className="size-3 animate-spin" />
                        <span>执行中</span>
                      </span>
                    ) : null}
                  </div>

                  <p className="mt-0.5 truncate text-xs text-muted-foreground">
                    {wf.description || "暂无描述"}
                  </p>

                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground/80">
                    <span>{nodeCount} 个节点</span>
                    <span aria-hidden="true">·</span>
                    <span className="inline-flex items-center gap-1">
                      {wf.schedule_status === "active" && <Clock className="size-3 text-indigo-500/80" />}
                      {scheduleBrief}
                    </span>
                    {latestRunInfo && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span className={latestRunInfo.tone}>
                          最近执行
                          {wf.latest_trigger_type === "schedule"
                            ? "（定时）"
                            : wf.latest_trigger_type === "test"
                              ? "（试运行）"
                              : ""}
                          ：{latestRunInfo.label}
                          {latestRunTime ? ` (${latestRunTime})` : ""}
                        </span>
                      </>
                    )}
                  </div>
                </CollectionRow>
              );
            })}
          </CollectionList>
        )}
      </CollectionScrollArea>

      {!isLoading && !isError && filteredWorkflows.length > 0 && (
        <div className="shrink-0 px-4 pt-3 pb-4 sm:px-8 sm:pb-6">
          <div className="mx-auto w-full max-w-[900px]">
            <ListPagination
              className="mt-0"
              totalItems={filteredWorkflows.length}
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
              testId="workflows-pagination"
            />
          </div>
        </div>
      )}
      <WorkflowExecutionSettingsModal
        session={session}
        workflow={scheduleTarget}
        onClose={() => setScheduleTarget(null)}
      />
    </section>
  );
}
