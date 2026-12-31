"use client";

import {
  AlertCircle,
  AlertTriangle,
  Archive,
  ArchiveRestore,
  CheckCircle2,
  ChevronDown,
  Clock,
  Code2,
  Loader2,
  Play,
  Settings2,
  Trash2,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import {
  workflowsApi,
  type AuthSession,
  type WorkflowDSL,
  type WorkflowRunItem,
  type WorkflowVersionItem,
} from "@/lib/api";
import { isWaitingWorkflowRunStatus } from "./workflowRunStatus";
import type { LocalizedNodeIssue, WorkflowValidationSummary } from "./workflowValidation";
import { WorkflowVersionSwitcher } from "./WorkflowVersionSwitcher";

/** Complete 270° clock arc (top, left, bottom) + hands + crisp bottom-right play triangle */
function RunHistoryGlyph({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.55"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M16.72 9.41A6.75 6.75 0 1 0 10.59 16.72" />
      <path d="M10 6.25V10l2.1 1.15" />
      <path d="M13.35 12.15 16.95 14.2 13.35 16.25Z" />
    </svg>
  );
}

function ChecklistGlyph({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.55"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <rect x="3.25" y="3.75" width="4.5" height="4.5" rx="1" />
      <path d="M10.5 6h6.25" />
      <path d="m3.5 14 1.7 1.7 3-3.2" />
      <path d="M10.5 14h6.25" />
    </svg>
  );
}

function EnvGlyph({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 22 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M3.5 6.2V4.7A1.7 1.7 0 0 1 5.2 3h11.6a1.7 1.7 0 0 1 1.7 1.7v1.5" />
      <path d="M18.5 13.8v1.5a1.7 1.7 0 0 1-1.7 1.7H5.2a1.7 1.7 0 0 1-1.7-1.7v-1.5" />
      <text
        x="11"
        y="12.5"
        textAnchor="middle"
        fill="currentColor"
        stroke="none"
        fontSize="6.7"
        fontWeight="700"
        fontFamily="ui-sans-serif, system-ui, sans-serif"
        letterSpacing="0.3"
      >
        ENV
      </text>
    </svg>
  );
}

function VariableXGlyph({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <rect x="3.25" y="3.25" width="13.5" height="13.5" rx="3" />
      <path d="M7.6 13.2 12.4 6.8" />
      <path d="M7.6 6.8c1.1 0 1.7 1.1 2.4 3.2.7 2.1 1.3 3.2 2.4 3.2" />
    </svg>
  );
}

function computeAnchorPos(anchor: HTMLElement | null, width: number, maxHeight: number) {
  if (!anchor || typeof window === "undefined") return { top: 52, left: 16 };
  const rect = anchor.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = rect.right - width;
  if (left < 8) left = Math.max(8, rect.left);
  if (left + width > vw - 8) left = Math.max(8, vw - width - 8);
  let top = rect.bottom + 6;
  if (top + maxHeight > vh - 8) {
    top = Math.max(8, rect.top - Math.min(maxHeight, 260) - 6);
  }
  return { top, left };
}

function formatRunClockTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatRelativeZh(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 60) return "刚刚";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins} 分钟前`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} 小时前`;
  const days = Math.floor(hrs / 24);
  return `${days} 天前`;
}

function runHistoryTitle(run: WorkflowRunItem): string {
  const clock = formatRunClockTime(run.started_at || run.created_at);
  const env = (run.environment || "").toLowerCase();
  const trig = (run.trigger_type || "").toLowerCase();
  if (env === "debug" || env === "test" || trig === "test") {
    return clock ? `Test Run (${clock})` : "Test Run";
  }
  const biz = run.business_key?.trim();
  if (biz) return clock ? `${biz} (${clock})` : biz;
  return clock ? `正式运行 (${clock})` : "正式运行";
}

function runHistorySubtitle(run: WorkflowRunItem): string {
  const env = (run.environment || "").toLowerCase();
  const trig = (run.trigger_type || "").toLowerCase();
  const sourceLabel =
    env === "debug"
      ? "调试"
      : env === "test"
        ? "测试"
        : trig === "api"
          ? "API"
          : trig === "schedule"
            ? "定时"
            : "正式";
  const rel = formatRelativeZh(run.started_at || run.created_at);
  return rel ? `${sourceLabel} · ${rel}` : sourceLabel;
}

export interface WorkflowTopToolbarProps {
  session?: AuthSession;
  workflowId?: string;
  archived?: boolean;
  archiveBusy?: boolean;
  debugOpen?: boolean;
  debugDisabled?: boolean;
  runsActive?: boolean;
  envOpen?: boolean;
  variablesOpen?: boolean;
  publishDisabled?: boolean;
  publishDisabledReason?: string;
  latestVersionNum?: number | null;
  publishedVersionId?: string | null;
  viewingVersionNum?: number | null;
  versions: WorkflowVersionItem[];
  selectedVersionId: string | null;
  dirty?: boolean;
  isRunning?: boolean;
  versionDisabled?: boolean;
  canRenameVersion?: boolean;
  activeDsl?: WorkflowDSL | null;
  validationSummary?: WorkflowValidationSummary;
  onToggleDebug: () => void;
  onToggleRuns: () => void;
  onSelectRun?: (runId: string) => void;
  onToggleEnvVars?: () => void;
  onOpenSettings: () => void;
  onToggleVariables: () => void;
  onPublish: () => void;
  onOpenApi: () => void;
  onToggleArchive?: () => void;
  deleteAction?: { onSelect: () => void; disabledReason?: string };
  onSelectVersion: (versionId: string | null) => void;
  onRenameVersion: (versionId: string, name: string) => Promise<void>;
  onOpenVersionApi?: (version: WorkflowVersionItem) => void;
  onFocusNode?: (nodeId: string) => void;
}

export function WorkflowTopToolbar({
  session,
  workflowId,
  archived = false,
  archiveBusy = false,
  debugOpen = false,
  debugDisabled = false,
  runsActive = false,
  envOpen = false,
  variablesOpen = false,
  publishDisabled = false,
  publishDisabledReason,
  latestVersionNum = null,
  publishedVersionId = null,
  viewingVersionNum = null,
  versions,
  selectedVersionId,
  dirty = false,
  isRunning = false,
  versionDisabled = false,
  canRenameVersion = true,
  activeDsl,
  validationSummary,
  onToggleDebug,
  onToggleRuns,
  onSelectRun,
  onToggleEnvVars,
  onOpenSettings,
  onToggleVariables,
  onPublish,
  onOpenApi,
  onToggleArchive,
  deleteAction,
  onSelectVersion,
  onRenameVersion,
  onOpenVersionApi,
  onFocusNode,
}: WorkflowTopToolbarProps) {
  const [runsOpen, setRunsOpen] = useState(false);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsItems, setRunsItems] = useState<WorkflowRunItem[]>([]);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [checklistOpen, setChecklistOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const [runsPos, setRunsPos] = useState({ top: 52, left: 16 });
  const [checklistPos, setChecklistPos] = useState({ top: 52, left: 16 });
  const [publishPos, setPublishPos] = useState({ top: 52, left: 16 });

  const runsBtnRef = useRef<HTMLButtonElement | null>(null);
  const runsMenuRef = useRef<HTMLDivElement | null>(null);
  const checklistBtnRef = useRef<HTMLButtonElement | null>(null);
  const checklistMenuRef = useRef<HTMLDivElement | null>(null);
  const publishBtnRef = useRef<HTMLButtonElement | null>(null);
  const publishMenuRef = useRef<HTMLDivElement | null>(null);

  const allIssues = useMemo(() => {
    if (!validationSummary) return [] as Array<LocalizedNodeIssue & { nodeTitle?: string }>;
    const nodeTitleMap = new Map<string, string>();
    for (const n of activeDsl?.nodes ?? []) {
      nodeTitleMap.set(n.id, n.title || n.id);
    }
    const list: Array<LocalizedNodeIssue & { nodeTitle?: string }> = [];
    for (const g of validationSummary.globalIssues) {
      list.push(g);
    }
    for (const [nodeId, items] of validationSummary.byNode.entries()) {
      const title = nodeTitleMap.get(nodeId) ?? nodeId;
      for (const item of items) {
        list.push({ ...item, nodeTitle: title });
      }
    }
    return list;
  }, [validationSummary, activeDsl]);

  const issueCount = allIssues.length;

  // Lazily fetch run history ONLY when the user explicitly opens the 运行历史 popover
  useEffect(() => {
    if (!runsOpen || !session || !workflowId) return;
    let cancelled = false;
    setRunsLoading(true);
    setRunsError(null);
    workflowsApi(session)
      .listRuns(workflowId, { limit: 15 })
      .then((res) => {
        if (!cancelled) setRunsItems(Array.isArray(res) ? res : []);
      })
      .catch((err) => {
        if (!cancelled) setRunsError(err instanceof Error ? err.message : "加载失败");
      })
      .finally(() => {
        if (!cancelled) setRunsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [runsOpen, session, workflowId]);

  const updatePositions = useCallback(() => {
    if (runsOpen) {
      setRunsPos(computeAnchorPos(runsBtnRef.current, 288, 360));
    }
    if (checklistOpen) {
      setChecklistPos(computeAnchorPos(checklistBtnRef.current, 320, 360));
    }
    if (publishOpen) {
      setPublishPos(computeAnchorPos(publishBtnRef.current, 232, 280));
    }
  }, [runsOpen, checklistOpen, publishOpen]);

  useLayoutEffect(() => {
    updatePositions();
  }, [updatePositions]);

  useEffect(() => {
    if (!runsOpen && !checklistOpen && !publishOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        runsOpen &&
        !runsMenuRef.current?.contains(target) &&
        !runsBtnRef.current?.contains(target)
      ) {
        setRunsOpen(false);
      }
      if (
        checklistOpen &&
        !checklistMenuRef.current?.contains(target) &&
        !checklistBtnRef.current?.contains(target)
      ) {
        setChecklistOpen(false);
      }
      if (
        publishOpen &&
        !publishMenuRef.current?.contains(target) &&
        !publishBtnRef.current?.contains(target)
      ) {
        setPublishOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setRunsOpen(false);
        setChecklistOpen(false);
        setPublishOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", updatePositions);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", updatePositions);
    };
  }, [runsOpen, checklistOpen, publishOpen, updatePositions]);

  // Global Alt+R shortcut for 测试运行
  useEffect(() => {
    if (archived || debugDisabled) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.key.toLowerCase() !== "r") return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      e.preventDefault();
      onToggleDebug();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [archived, debugDisabled, onToggleDebug]);

  return (
    <div
      data-testid="workflow-top-toolbar"
      className="flex shrink-0 items-center gap-2 text-xs"
    >
      {/* Group 1: [▶ 测试运行 Alt R | 运行历史 | 检查清单(badge)] */}
      <div className="inline-flex h-9 shrink-0 items-center rounded-[10px] border border-border/80 bg-muted/45 px-1 shadow-2xs dark:border-white/[0.1] dark:bg-[#222327]">
        <button
          type="button"
          data-testid="workflow-debug-toggle-btn"
          disabled={archived || debugDisabled}
          aria-pressed={debugOpen}
          title={
            archived
              ? "工作流已归档"
              : debugOpen
                ? "关闭试运行面板并清除临时状态 (Alt+R)"
                : "打开试运行面板 (Alt+R)"
          }
          onClick={() => {
            setRunsOpen(false);
            setChecklistOpen(false);
            setPublishOpen(false);
            onToggleDebug();
          }}
          className={`inline-flex h-7 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-2 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
            debugOpen
              ? "bg-foreground/[0.09] text-foreground dark:bg-white/[0.12]"
              : "text-foreground/85 hover:bg-foreground/[0.06] hover:text-foreground dark:text-neutral-200 dark:hover:bg-white/[0.07]"
          }`}
        >
          <Play
            className={`size-3.5 shrink-0 ${
              debugOpen ? "text-[#155EEF] dark:text-blue-400" : "text-muted-foreground"
            }`}
          />
          <span>测试运行</span>
          <span className="ml-0.5 hidden items-center gap-0.5 sm:inline-flex" aria-hidden="true">
            <kbd className="rounded-[5px] bg-foreground/[0.07] px-1 py-0.5 font-sans text-[10px] font-medium leading-none text-muted-foreground dark:bg-white/[0.09] dark:text-neutral-400">
              Alt
            </kbd>
            <kbd className="rounded-[5px] bg-foreground/[0.07] px-1 py-0.5 font-sans text-[10px] font-medium leading-none text-muted-foreground dark:bg-white/[0.09] dark:text-neutral-400">
              R
            </kbd>
          </span>
        </button>

        <span aria-hidden="true" className="mx-1 h-4 w-px bg-border/85 dark:bg-white/[0.1]" />

        <button
          ref={runsBtnRef}
          type="button"
          data-testid="workflow-runs-toggle-btn"
          aria-label="运行历史"
          aria-haspopup="dialog"
          aria-expanded={runsOpen}
          title={runsActive ? "运行历史（点击查看或返回编排）" : "查看运行历史"}
          onClick={() => {
            setChecklistOpen(false);
            setPublishOpen(false);
            setRunsOpen((v) => !v);
          }}
          className={`inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg transition-colors ${
            runsOpen || runsActive
              ? "bg-[#155EEF]/15 text-[#155EEF] dark:bg-[#155EEF]/25 dark:text-blue-300"
              : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground dark:hover:bg-white/[0.07] dark:hover:text-neutral-100"
          }`}
        >
          <RunHistoryGlyph className="size-[18px]" />
        </button>

        <button
          ref={checklistBtnRef}
          type="button"
          data-testid="workflow-checklist-btn"
          aria-label="流程检查清单"
          aria-haspopup="menu"
          aria-expanded={checklistOpen}
          title={issueCount > 0 ? `存在 ${issueCount} 项配置待完善` : "流程检查清单：配置完整"}
          onClick={() => {
            setRunsOpen(false);
            setPublishOpen(false);
            setChecklistOpen((v) => !v);
          }}
          className={`relative ml-0.5 inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg transition-colors ${
            checklistOpen
              ? "bg-foreground/[0.1] text-foreground dark:bg-white/[0.14] dark:text-white"
              : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground dark:hover:bg-white/[0.07] dark:hover:text-neutral-100"
          }`}
        >
          <ChecklistGlyph className="size-[17px]" />
          {issueCount > 0 && (
            <span
              data-testid="workflow-checklist-badge"
              className="pointer-events-none absolute -top-1.5 -right-1.5 flex h-[17px] min-w-[17px] items-center justify-center rounded-full bg-amber-500 px-1 text-[10px] font-semibold leading-none text-white tabular-nums ring-2 ring-background"
            >
              {issueCount > 99 ? "99+" : issueCount}
            </span>
          )}
        </button>
      </div>

      {/* Group 2: [ENV | x] */}
      <div className="inline-flex h-9 shrink-0 items-center gap-0.5 rounded-[10px] border border-border/80 bg-muted/45 px-1 shadow-2xs dark:border-white/[0.1] dark:bg-[#222327]">
        <button
          type="button"
          data-testid="workflow-env-vars-btn"
          aria-label="环境变量"
          aria-pressed={envOpen}
          title="环境变量"
          onClick={() => {
            setRunsOpen(false);
            setChecklistOpen(false);
            setPublishOpen(false);
            if (onToggleEnvVars) onToggleEnvVars();
            else onOpenSettings();
          }}
          className={`inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg transition-colors ${
            envOpen
              ? "bg-foreground/[0.1] text-foreground dark:bg-white/[0.14] dark:text-white"
              : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground dark:hover:bg-white/[0.07] dark:hover:text-neutral-100"
          }`}
        >
          <EnvGlyph className="size-[19px]" />
        </button>
        <button
          type="button"
          data-testid="workflow-variables-btn"
          aria-label="系统变量"
          aria-pressed={variablesOpen}
          title="系统变量与共享状态"
          onClick={() => {
            setRunsOpen(false);
            setChecklistOpen(false);
            setPublishOpen(false);
            onToggleVariables();
          }}
          className={`inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg transition-colors ${
            variablesOpen
              ? "bg-foreground/[0.1] text-foreground dark:bg-white/[0.14] dark:text-white"
              : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground dark:hover:bg-white/[0.07] dark:hover:text-neutral-100"
          }`}
        >
          <VariableXGlyph className="size-[17px]" />
        </button>
      </div>

      {/* Group 3: Blue Primary [发布 v] */}
      <button
        ref={publishBtnRef}
        type="button"
        data-testid="workflow-publish-menu-btn"
        aria-haspopup="menu"
        aria-expanded={publishOpen}
        onClick={() => {
          setRunsOpen(false);
          setChecklistOpen(false);
          setPublishOpen((v) => !v);
        }}
        className={`inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-[10px] px-3.5 text-xs font-medium shadow-2xs transition-colors ${
          archived
            ? "border border-border bg-muted text-muted-foreground hover:bg-muted/80"
            : "bg-[#155EEF] text-white hover:bg-[#1455db]"
        }`}
      >
        <span>{archived ? "已归档" : "发布"}</span>
        <ChevronDown
          className={`size-3.5 opacity-90 transition-transform duration-150 ${publishOpen ? "rotate-180" : ""}`}
        />
      </button>

      {/* Group 4: Square Version History Icon Button [↺] */}
      <WorkflowVersionSwitcher
        variant="icon"
        versions={versions}
        selectedVersionId={selectedVersionId}
        publishedVersionId={publishedVersionId}
        dirty={dirty}
        isRunning={isRunning}
        disabled={versionDisabled}
        canRename={canRenameVersion}
        onSelectVersion={onSelectVersion}
        onRenameVersion={onRenameVersion}
        onOpenVersionApi={onOpenVersionApi}
      />

      {/* Run History Popover (matching reference screenshot) */}
      {runsOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={runsMenuRef}
            role="dialog"
            aria-label="运行历史"
            data-testid="workflow-runs-popover"
            style={{ top: runsPos.top, left: runsPos.left, width: 288 }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[120] overflow-hidden rounded-2xl border border-border/85 bg-popover text-popover-foreground shadow-2xl dark:border-white/[0.1] dark:bg-[#1f2024]"
          >
            <div className="flex items-center justify-between px-4 pt-3.5 pb-2">
              <span className="text-[14px] font-semibold text-foreground">运行历史</span>
              <button
                type="button"
                aria-label="关闭运行历史"
                onClick={() => setRunsOpen(false)}
                className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            </div>

            <div className="max-h-72 overflow-y-auto px-2 pb-2">
              {runsLoading ? (
                <div className="flex items-center justify-center gap-2 py-6 text-xs text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" />
                  <span>正在加载…</span>
                </div>
              ) : runsError ? (
                <div className="px-2 py-4 text-center text-xs text-destructive">{runsError}</div>
              ) : runsItems.length === 0 ? (
                <div className="px-2 py-6 text-center text-xs text-muted-foreground">
                  暂无运行记录
                </div>
              ) : (
                <div className="space-y-0.5">
                  {runsItems.map((run) => {
                    const st = run.status;
                    return (
                      <button
                        key={run.workflow_run_id}
                        type="button"
                        data-testid={`runs-popover-item-${run.workflow_run_id}`}
                        onClick={() => {
                          setRunsOpen(false);
                          if (onSelectRun) onSelectRun(run.workflow_run_id);
                          else onToggleRuns();
                        }}
                        className="flex w-full cursor-pointer items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors hover:bg-accent/70"
                      >
                        <span className="mt-0.5 shrink-0">
                          {st === "COMPLETED" ? (
                            <CheckCircle2 className="size-4 text-emerald-500" />
                          ) : st === "FAILED" || st === "CANCELLED" ? (
                            <XCircle className="size-4 text-rose-500" />
                          ) : isWaitingWorkflowRunStatus(st) ? (
                            <Clock className="size-4 text-amber-500" />
                          ) : (
                            <Loader2 className="size-4 animate-spin text-sky-500" />
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[12.5px] font-semibold text-foreground">
                            {runHistoryTitle(run)}
                          </span>
                          <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                            {runHistorySubtitle(run)}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="border-t border-border/60 p-1.5">
              <button
                type="button"
                data-testid="workflow-runs-view-all-btn"
                onClick={() => {
                  setRunsOpen(false);
                  onToggleRuns();
                }}
                className="flex h-8 w-full cursor-pointer items-center justify-center rounded-xl text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
              >
                {runsActive ? "返回编排画布" : "查看全部运行记录"}
              </button>
            </div>
          </div>,
          document.body,
        )}

      {/* Checklist Popover */}
      {checklistOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={checklistMenuRef}
            role="dialog"
            aria-label="流程检查清单"
            data-testid="workflow-checklist-popover"
            style={{ top: checklistPos.top, left: checklistPos.left, width: 320 }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[120] overflow-hidden rounded-2xl border border-border/85 bg-popover text-xs text-popover-foreground shadow-xl"
          >
            <div className="flex items-center justify-between border-b border-border/60 px-3.5 py-2.5">
              <span className="font-semibold text-foreground">流程检查清单</span>
              <span className="text-[11px] text-muted-foreground tabular-nums">
                {issueCount > 0 ? `${issueCount} 项待处理` : "全部通过"}
              </span>
            </div>
            <div className="max-h-72 overflow-y-auto p-1.5">
              {issueCount === 0 ? (
                <div className="flex items-center gap-2 rounded-xl px-2.5 py-3 text-emerald-600 dark:text-emerald-400">
                  <CheckCircle2 className="size-4 shrink-0" />
                  <span>所有节点配置完整，可随时试运行或发布。</span>
                </div>
              ) : (
                <div className="space-y-1">
                  {allIssues.map((item, idx) => {
                    const isWarn = item.severity === "warning";
                    return (
                      <button
                        key={`${item.code}-${item.nodeId ?? "global"}-${idx}`}
                        type="button"
                        onClick={() => {
                          if (item.nodeId && onFocusNode) {
                            onFocusNode(item.nodeId);
                            setChecklistOpen(false);
                          }
                        }}
                        className={`flex w-full items-start gap-2 rounded-xl px-2.5 py-2 text-left transition-colors ${
                          item.nodeId && onFocusNode
                            ? "cursor-pointer hover:bg-accent"
                            : "cursor-default"
                        }`}
                      >
                        {isWarn ? (
                          <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-500" />
                        ) : (
                          <AlertCircle className="mt-0.5 size-3.5 shrink-0 text-rose-500" />
                        )}
                        <span className="min-w-0 flex-1">
                          {item.nodeTitle && (
                            <span className="block truncate font-medium text-foreground">
                              {item.nodeTitle}
                              {item.fieldLabel ? ` · ${item.fieldLabel}` : ""}
                            </span>
                          )}
                          <span className="mt-0.5 block leading-relaxed text-muted-foreground">
                            {item.message}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>,
          document.body,
        )}

      {/* Publish Dropdown Popover */}
      {publishOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={publishMenuRef}
            role="menu"
            aria-label="发布与接入菜单"
            data-testid="workflow-publish-menu"
            style={{ top: publishPos.top, left: publishPos.left, width: 232 }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[120] max-h-[calc(100dvh-1rem)] overflow-y-auto rounded-2xl border border-border/85 bg-popover p-2 text-xs text-popover-foreground shadow-xl"
          >
            <div className="px-2 pt-1 pb-2">
              <div className="text-[11px] text-muted-foreground">
                {publishedVersionId && latestVersionNum
                  ? `当前最新发布：v${latestVersionNum}`
                  : "当前尚未发布正式版本"}
              </div>
              {viewingVersionNum !== null && (
                <div className="mt-0.5 text-[11px] text-indigo-600 dark:text-indigo-400">
                  正在预览历史版本 v{viewingVersionNum}
                </div>
              )}
              {!archived && (
                <button
                  type="button"
                  role="menuitem"
                  data-testid="workflow-publish-btn"
                  disabled={publishDisabled}
                  title={publishDisabledReason}
                  onClick={() => {
                    setPublishOpen(false);
                    onPublish();
                  }}
                  className="mt-2 flex h-8 w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-[#155EEF] px-3 text-xs font-medium text-white transition-colors hover:bg-[#1455db] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Upload className="size-3.5" />
                  <span>{publishedVersionId ? "发布更新版本" : "发布新版本"}</span>
                </button>
              )}
              {publishDisabled && publishDisabledReason && !archived && (
                <p className="mt-1.5 text-[10.5px] leading-snug text-muted-foreground">
                  {publishDisabledReason}
                </p>
              )}
            </div>

            <div className="my-1 border-t border-border/60" />

            <button
              type="button"
              role="menuitem"
              data-testid="workflow-api-integration-btn"
              onClick={() => {
                setPublishOpen(false);
                onOpenApi();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
            >
              <Code2 className="size-3.5 text-muted-foreground" />
              <span>API 接入与密钥</span>
            </button>

            <button
              type="button"
              role="menuitem"
              data-testid="workflow-open-settings-btn"
              onClick={() => {
                setPublishOpen(false);
                onOpenSettings();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
            >
              <Settings2 className="size-3.5 text-muted-foreground" />
              <span>环境与定时设置</span>
            </button>

            {onToggleArchive && (
              <>
                <div className="my-1 border-t border-border/60" />
                <button
                  type="button"
                  role="menuitem"
                  data-testid="workflow-archive-btn"
                  disabled={archiveBusy}
                  onClick={() => {
                    setPublishOpen(false);
                    onToggleArchive();
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-accent disabled:opacity-50"
                >
                  {archived ? (
                    <ArchiveRestore className="size-3.5" />
                  ) : (
                    <Archive className="size-3.5" />
                  )}
                  <span>{archived ? "恢复工作流" : "归档工作流"}</span>
                </button>
              </>
            )}
            {deleteAction && (
              <button
                type="button"
                role="menuitem"
                disabled={archiveBusy || versionDisabled || dirty || !!deleteAction.disabledReason}
                title={deleteAction.disabledReason}
                onClick={() => {
                  setPublishOpen(false);
                  deleteAction.onSelect();
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-destructive transition-colors hover:bg-destructive/10 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Trash2 className="size-3.5" />
                <span>删除工作流</span>
              </button>
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
