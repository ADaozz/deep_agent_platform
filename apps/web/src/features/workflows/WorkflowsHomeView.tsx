"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Clock,
  Loader2,
  Plus,
  Search,
  ShieldAlert,
  ShieldCheck,
  Workflow,
  X,
} from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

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
import { workflowStatusMeta } from "./WorkflowCard";

type WorkflowFilter = "all" | "active" | "published" | "draft" | "archived";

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
    activeProjectId ? `project:${activeProjectId}` : "all",
  );
  const [creating, setCreating] = useState(false);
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
      scrollTop: scrollRef.current?.scrollTop ?? initialMemory.scrollTop,
    });
  }, [memoryKey, query, filter, initialMemory.scrollTop]);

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
      return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
    });
  }, [workflows, filter, query, pinnedSet]);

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
          {/* Header: Title + Single Primary Action */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-foreground">工作流</h1>
              <p className="mt-1 text-sm text-muted-foreground">
                用自然语言描述目标与节点，沉淀为可试运行、可定时调度的自动化流程
              </p>
            </div>
            <button
              type="button"
              data-testid="workflows-home-create-btn"
              disabled={creating}
              onClick={() => void handleCreateWorkflow()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900"
            >
              {creating ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
              <span>新建工作流</span>
            </button>
          </div>

          {/* Search + Scope/Project Filter + Lightweight Filters */}
          <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <div className="relative flex-1 sm:max-w-xs">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground/70" />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="搜索工作流名称或描述…"
                  aria-label="搜索工作流"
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
              <div className="w-40 shrink-0" data-testid="workflows-scope-filter">
                <SelectMenu
                  ariaLabel="按作用域或项目筛选工作流"
                  value={scopeFilter}
                  onChange={setScopeFilter}
                  options={[
                    { value: "all", label: "全部范围" },
                    { value: "tenant", label: "组织工作流" },
                    { value: "personal", label: "个人工作流" },
                    ...projects.map((p) => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
                  ]}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1 text-xs" role="tablist" aria-label="工作流筛选">
              {(
                [
                  { id: "all", label: `全部${counts.all > 0 ? ` (${counts.all})` : ""}` },
                  { id: "active", label: `进行中${counts.active > 0 ? ` (${counts.active})` : ""}` },
                  { id: "published", label: `已发布${counts.published > 0 ? ` (${counts.published})` : ""}` },
                  { id: "draft", label: `草稿${counts.draft > 0 ? ` (${counts.draft})` : ""}` },
                  { id: "archived", label: `已归档${counts.archived > 0 ? ` (${counts.archived})` : ""}` },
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
        maskTestId="workflows-scroll-fade-mask"
        scrollTestId="workflows-scroll-container"
        ariaLabel="工作流列表"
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
            <span>正在加载工作流…</span>
          </div>
        ) : isError ? (
          <div
            role="alert"
            className="flex flex-col items-center justify-center rounded-2xl border border-border/70 bg-background/60 px-6 py-16 text-center"
          >
            {isForbiddenError(error) ? (
              <>
                <ShieldAlert className="size-7 text-muted-foreground/70" />
                <p className="mt-3 text-sm font-medium text-foreground">暂无权限查看工作流</p>
                <p className="mt-1 text-xs text-muted-foreground">请确认当前空间权限后重试。</p>
              </>
            ) : (
              <>
                <AlertCircle className="size-7 text-rose-500/80" />
                <p className="mt-3 text-sm font-medium text-foreground">无法加载工作流列表</p>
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
        ) : filteredWorkflows.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-border/80 bg-background/40 px-6 py-16 text-center">
            <Workflow className="size-7 text-muted-foreground/50" />
            <p className="mt-3 text-sm font-medium text-foreground">
              {query.trim()
                ? "未找到匹配的工作流"
                : filter === "active"
                  ? "当前没有运行中或待处理的工作流"
                  : filter === "published"
                    ? "暂无已发布工作流"
                    : filter === "draft"
                      ? "暂无工作流草稿"
                      : filter === "archived"
                        ? "暂无已归档工作流"
                        : "还没有工作流"}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              {query.trim()
                ? "尝试更换关键词或切换筛选条件。"
                : "点击「新建工作流」，在画布中通过自然语言即可生成并调试。"}
            </p>
          </div>
        ) : (
          <div className="divide-y divide-border/60 rounded-2xl border border-border/70 bg-background/70">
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
                <div
                  key={wf.workflow_id}
                  data-testid={`workflow-list-item-${wf.workflow_id}`}
                  data-definition-status={defStatus}
                  data-schedule-status={wf.schedule_status ?? "none"}
                  data-latest-run-status={wf.latest_run_status ?? "none"}
                  role="button"
                  tabIndex={0}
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
                  className={`group/row flex cursor-pointer items-center gap-3.5 px-4 py-3.5 transition-colors first:rounded-t-2xl last:rounded-b-2xl focus-visible:bg-foreground/[0.04] focus-visible:outline-none ${
                    menuActive ? "bg-foreground/[0.04]" : "hover:bg-foreground/[0.03]"
                  }`}
                >
                  <div className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-foreground/[0.05] text-foreground/75">
                    <Workflow className="size-4" />
                  </div>

                  <div className="min-w-0 flex-1">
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
                      {/* Ownership path badge */}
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
                      {/* Definition status (distinct from schedule & run status) */}
                      <span className="text-[11px] text-muted-foreground">
                        {defStatus === "archived"
                          ? "已归档"
                          : defStatus === "published"
                            ? `已发布 v${wf.latest_version_num}`
                            : "草稿"}
                      </span>
                      {/* Lightweight active / waiting hint ONLY when active */}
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

                    {/* Metadata line: Node count · Schedule/Trigger status · Latest run status & time */}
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
                  </div>

                  {!isRenaming && (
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
                      onMenuOpenChange={(open) => setOpenMenuId(open ? wf.workflow_id : null)}
                    />
                  )}
                </div>
              );
            })}
          </div>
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
    </section>
  );
}
