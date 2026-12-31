"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpDown,
  Clock,
  Loader2,
  Plus,
  ShieldAlert,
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
import { analyzeWorkflowTopology } from "./workflowMiniGraph";
import { WorkflowMiniTopology } from "./WorkflowMiniTopology";
import { workflowStatusMeta } from "./workflowRunStatus";
import { WorkflowExecutionSettingsModal } from "./WorkflowExecutionSettingsModal";

type WorkflowFilter = "all" | "active" | "failed" | "published" | "draft" | "archived";
type WorkflowSort = "updated_desc" | "latest_run_at" | "name_asc";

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

function formatScheduleCompact(wf: WorkflowItem): { label: string; title?: string } {
  const status = wf.schedule_status ?? "none";
  if (status === "active") {
    let nextLabel: string | undefined;
    if (wf.next_run_at) {
      const d = new Date(wf.next_run_at);
      if (!Number.isNaN(d.getTime())) {
        const pad = (n: number) => String(n).padStart(2, "0");
        nextLabel = `下次执行 ${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
      }
    }
    if (wf.cron_expr) {
      return { label: `定时 · ${wf.cron_expr}`, title: nextLabel };
    }
    if (nextLabel) {
      return { label: `定时 · ${nextLabel.replace(/^下次执行 /, "")}`, title: nextLabel };
    }
    return { label: "定时运行" };
  }
  if (status === "paused") {
    return { label: wf.cron_expr ? `定时已暂停 · ${wf.cron_expr}` : "定时已暂停" };
  }
  return { label: "手动触发" };
}

function buildRowTopologyCues(dsl: WorkflowDSL | null | undefined): string[] {
  const summary = analyzeWorkflowTopology(dsl);
  if (summary.nodeCount === 0) return [];
  const cues: string[] = [];
  if (summary.hasParallel) cues.push("并行");
  if (summary.conditionCount > 0) cues.push("条件");
  if (summary.loopCount > 0) cues.push("循环");
  if (summary.humanReviewCount > 0) cues.push("人工审核");
  if (summary.subworkflowCount > 0) cues.push("子流程");
  return cues;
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
      initialMemory.filter === "failed" ||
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
    initialMemory.sort === "name_asc" || initialMemory.sort === "latest_run_at"
      ? initialMemory.sort
      : "updated_desc",
  );
  const [creating, setCreating] = useState(false);
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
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
  const prevActiveProjectIdRef = useRef<string | null>(activeProjectId);

  useEffect(() => {
    if (prevActiveProjectIdRef.current === activeProjectId) return;
    prevActiveProjectIdRef.current = activeProjectId;
    setScopeFilter(activeProjectId ? `project:${activeProjectId}` : "all");
  }, [activeProjectId]);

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
    let failed = 0;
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
      if (wf.latest_run_status === "FAILED") {
        failed += 1;
      }
    }
    return { all, active, failed, published, draft, archived };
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
        if (filter === "failed" && wf.latest_run_status !== "FAILED") return false;
        if (
          filter === "active" &&
          (wf.active_run_count ?? 0) === 0 &&
          (wf.waiting_human_count ?? 0) === 0
        ) {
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
      if (sortBy === "latest_run_at") {
        const aRun = a.latest_run_at ? Date.parse(a.latest_run_at) : Number.NEGATIVE_INFINITY;
        const bRun = b.latest_run_at ? Date.parse(b.latest_run_at) : Number.NEGATIVE_INFINITY;
        const aSafe = Number.isFinite(aRun) ? aRun : Number.NEGATIVE_INFINITY;
        const bSafe = Number.isFinite(bRun) ? bRun : Number.NEGATIVE_INFINITY;
        if (aSafe !== bSafe) return bSafe - aSafe;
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

  const { data: templates = [], isLoading: templatesLoading } = useQuery({
    queryKey: ["workflow-templates", session.tenantId],
    queryFn: ({ signal }) => workflowsApi(session).listTemplates(signal),
    enabled: templateModalOpen,
    staleTime: 60_000,
  });

  const handleCreateFromTemplate = async (templateId: string, templateName: string) => {
    if (creating) return;
    setCreating(true);
    setActionError(null);
    try {
      const inheritedProjectId = selectedProjectFilterId ?? activeProjectId ?? null;
      const inheritedVisibility: "personal" | "project" | "tenant" =
        selectedVisibilityFilter ?? (inheritedProjectId ? "project" : "personal");
      const created = await workflowsApi(session).createFromTemplate({
        template_id: templateId,
        workspace_id: session.workspaceId,
        name: templateName,
        visibility: inheritedVisibility,
        project_id: inheritedVisibility === "project" ? inheritedProjectId : null,
      });
      setTemplateModalOpen(false);
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
      ]);
      onSelectWorkflow(created.workflow_id);
    } catch (err) {
      setActionError(
        isForbiddenError(err)
          ? "当前空间无权从模板创建工作流。"
          : err instanceof Error
            ? err.message
            : "从模板创建工作流失败，请稍后重试",
      );
    } finally {
      setCreating(false);
    }
  };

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
            description="用自然语言描述目标与节点，沉淀为可运行、可定时调度的自动化流程"
            action={
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  data-testid="workflows-home-templates-btn"
                  disabled={creating}
                  onClick={() => setTemplateModalOpen(true)}
                  className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-border/80 bg-background px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted/70 disabled:opacity-50"
                >
                  <Workflow className="size-3.5 text-muted-foreground" />
                  <span>从模板创建</span>
                </button>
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
              </div>
            }
          />

          <CollectionToolbar
            searchValue={query}
            onSearchChange={setQuery}
            searchPlaceholder="搜索工作流名称或描述…"
            searchAriaLabel="搜索工作流"
            filters={
              <div className="w-28 shrink-0 sm:w-32" data-testid="workflows-scope-filter">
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
              { id: "failed" as const, label: "失败", count: counts.failed },
              { id: "published" as const, label: "已发布", count: counts.published },
              { id: "draft" as const, label: "草稿", count: counts.draft },
              { id: "archived" as const, label: "已归档", count: counts.archived },
            ]}
            activeTab={filter}
            onTabChange={setFilter}
            tabListAriaLabel="工作流筛选"
            sortControl={
              <div className="w-28 shrink-0" data-testid="workflows-sort-select">
                <SelectMenu
                  variant="pill"
                  ariaLabel="排序工作流"
                  value={sortBy}
                  onChange={(v) => setSortBy(v as WorkflowSort)}
                  options={[
                    { value: "updated_desc", label: "最近更新", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "latest_run_at", label: "最近执行", icon: <ArrowUpDown className="size-3.5" /> },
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
              className="mt-4 flex items-center justify-between gap-2 rounded-xl border border-destructive/25 bg-destructive/[0.06] px-3.5 py-2 text-xs text-destructive"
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
                  : filter === "failed"
                    ? "暂无执行失败的工作流"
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
              const hasSparklineNodes = (wf.draft_dsl?.nodes?.length ?? 0) > 0;
              const topologyCues = buildRowTopologyCues(wf.draft_dsl);
              const scheduleInfo = formatScheduleCompact(wf);
              const waitingCount = wf.waiting_human_count ?? 0;
              const activeCount = wf.active_run_count ?? 0;
              const isWaiting = waitingCount > 0;
              const isActive = !isWaiting && activeCount > 0;
              const isFailed = !isWaiting && !isActive && wf.latest_run_status === "FAILED";
              const latestRunInfo = wf.latest_run_status ? workflowStatusMeta(wf.latest_run_status) : null;
              const latestRunTime = formatRelativeActivity(wf.latest_run_at);
              const updatedTime = formatRelativeActivity(wf.updated_at);
              const triggerSuffix =
                wf.latest_trigger_type === "schedule"
                  ? "（定时）"
                  : wf.latest_trigger_type === "test"
                    ? "（试运行）"
                    : "";
              const description = wf.description?.trim();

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
                  className="duration-150 ease-out"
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
                    <div className="flex size-9 items-center justify-center rounded-lg border border-border/60 bg-muted/35 text-foreground/70">
                      <Workflow className="size-4" aria-hidden="true" />
                    </div>
                  }
                  trailing={
                    <div className="min-w-[152px] text-right">
                      <div
                        className="flex items-center justify-end gap-1.5 text-xs"
                        title={!isWaiting && !isActive && !isFailed ? scheduleInfo.title : undefined}
                      >
                        {isWaiting ? (
                          <>
                            <span
                              aria-hidden="true"
                              className="size-1.5 shrink-0 rounded-full bg-amber-500"
                            />
                            <span className="font-medium text-amber-700 dark:text-amber-400">
                              等待人工处理{waitingCount > 1 ? ` (${waitingCount})` : ""}
                            </span>
                          </>
                        ) : isActive ? (
                          <>
                            <span
                              aria-hidden="true"
                              className="size-1.5 shrink-0 rounded-full bg-sky-500"
                            />
                            <span className="font-medium text-sky-700 dark:text-sky-400">
                              执行中{activeCount > 1 ? ` (${activeCount})` : ""}
                            </span>
                          </>
                        ) : isFailed ? (
                          <>
                            <span
                              aria-hidden="true"
                              className="size-1.5 shrink-0 rounded-full bg-destructive"
                            />
                            <span className="font-medium text-destructive">执行失败</span>
                          </>
                        ) : (
                          <>
                            {wf.schedule_status === "active" && (
                              <Clock
                                className="size-3 shrink-0 text-muted-foreground/75"
                                aria-hidden="true"
                              />
                            )}
                            <span
                              className={
                                wf.schedule_status === "active"
                                  ? "font-mono text-[11px] tabular-nums text-foreground/80"
                                  : "text-xs text-muted-foreground"
                              }
                            >
                              {scheduleInfo.label}
                            </span>
                          </>
                        )}
                      </div>

                      {latestRunInfo ? (
                        <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground/75">
                          {isWaiting || isActive || isFailed
                            ? `最近执行${triggerSuffix}${latestRunTime ? ` · ${latestRunTime}` : ""}`
                            : `最近执行${triggerSuffix} · ${latestRunInfo.label}${latestRunTime ? ` · ${latestRunTime}` : ""}`}
                        </div>
                      ) : updatedTime ? (
                        <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground/65">
                          更新于 {updatedTime}
                        </div>
                      ) : null}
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
                  {/* Line 1: Crisp Title & Understated Inline Metadata */}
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
                        className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-0.5 text-[14.5px] font-medium text-foreground outline-none focus:border-foreground/40"
                      />
                    ) : (
                      <span className="truncate text-[14.5px] font-medium text-foreground">
                        {wf.name}
                      </span>
                    )}

                    {defStatus === "published" ? (
                      <>
                        <span
                          data-testid={`workflow-status-badge-${wf.workflow_id}`}
                          className="shrink-0 rounded border border-border/65 px-1.5 py-px text-[10.5px] font-medium text-foreground/75"
                        >
                          已发布
                        </span>
                        <span
                          data-testid={`workflow-version-badge-${wf.workflow_id}`}
                          className="shrink-0 font-mono text-[10.5px] tabular-nums text-muted-foreground"
                        >
                          v{wf.latest_version_num}
                        </span>
                      </>
                    ) : (
                      <span
                        data-testid={`workflow-status-badge-${wf.workflow_id}`}
                        className="shrink-0 rounded border border-border/60 px-1.5 py-px text-[10.5px] text-muted-foreground"
                      >
                        {defStatus === "archived" ? "已归档" : "草稿"}
                      </span>
                    )}

                    <span
                      data-testid={`workflow-scope-badge-${wf.workflow_id}`}
                      className="shrink-0 rounded border border-border/55 bg-muted/25 px-1.5 py-px text-[10px] text-muted-foreground"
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
                        className="shrink-0 rounded border border-border/55 px-1.5 py-px text-[10px] text-muted-foreground/80"
                        title={`关联至项目：${wf.linked_project_names!.join("、")}`}
                      >
                        关联 {wf.linked_project_names!.slice(0, 2).join("、")}
                        {wf.linked_project_names!.length > 2
                          ? ` +${wf.linked_project_names!.length - 2}`
                          : ""}
                      </span>
                    )}
                  </div>

                  {/* Line 2: Optional Description */}
                  {description && (
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">{description}</p>
                  )}

                  {/* Line 3: Compact Topology Sparkline + Quiet Structural Cues */}
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground/80">
                    {hasSparklineNodes && (
                      <WorkflowMiniTopology dsl={wf.draft_dsl} variant="sparkline" />
                    )}
                    <span className="tabular-nums">{nodeCount} 个节点</span>
                    {topologyCues.map((cue) => (
                      <React.Fragment key={cue}>
                        <span aria-hidden="true" className="text-muted-foreground/45">·</span>
                        <span>{cue}</span>
                      </React.Fragment>
                    ))}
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
      {templateModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          data-testid="workflow-templates-modal"
          onClick={() => setTemplateModalOpen(false)}
        >
          <div
            className="w-full max-w-2xl rounded-2xl border border-border bg-card shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border/70 px-5 py-3.5">
              <div>
                <h3 className="text-sm font-semibold text-foreground">从初始模板创建工作流</h3>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  所有业务形态均由正交原语组合而成，创建后可自由编辑或作为子流程被其他工作流复用
                </p>
              </div>
              <button
                type="button"
                aria-label="关闭模板弹窗"
                onClick={() => setTemplateModalOpen(false)}
                className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="size-4" />
              </button>
            </div>
            <div className="max-h-[65vh] space-y-2.5 overflow-y-auto p-5">
              {templatesLoading ? (
                <div className="flex items-center justify-center gap-2 py-10 text-xs text-muted-foreground">
                  <Loader2 className="size-4 animate-spin" />
                  <span>正在加载初始模板…</span>
                </div>
              ) : (
                templates.map((tpl) => (
                  <div
                    key={tpl.template_id}
                    data-testid={`workflow-template-card-${tpl.template_id}`}
                    className="flex items-start justify-between gap-4 rounded-xl border border-border/75 bg-background/70 p-3.5 transition-colors hover:border-foreground/25"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-medium text-foreground">{tpl.name}</span>
                        <span className="rounded border border-border/70 bg-muted/40 px-1.5 py-px text-[10px] text-muted-foreground">
                          {tpl.category}
                        </span>
                        <span className="font-mono text-[10px] text-muted-foreground/80">
                          {tpl.node_count} 节点
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed text-muted-foreground">{tpl.description}</p>
                    </div>
                    <button
                      type="button"
                      disabled={creating}
                      onClick={() => void handleCreateFromTemplate(tpl.template_id, tpl.name)}
                      className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg bg-foreground px-3 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      使用模板
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
