"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Clock, Loader2, Play } from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowItem,
  type WorkflowScheduleItem,
  workflowsApi,
} from "@/lib/api";

type TriggerMode = "manual" | "schedule";

const CRON_PRESETS: ReadonlyArray<{ label: string; expr: string }> = [
  { label: "每小时", expr: "0 * * * *" },
  { label: "每天 09:00", expr: "0 9 * * *" },
  { label: "工作日 09:00", expr: "0 9 * * 1-5" },
  { label: "每周五 17:00", expr: "0 17 * * 5" },
  { label: "每月 1 日 09:00", expr: "0 9 1 * *" },
];

const TIMEZONE_OPTIONS = [
  { value: "Asia/Shanghai", label: "Asia/Shanghai (UTC+8)" },
  { value: "UTC", label: "UTC (UTC+0)" },
  { value: "Asia/Tokyo", label: "Asia/Tokyo (UTC+9)" },
  { value: "America/New_York", label: "America/New_York" },
  { value: "Europe/London", label: "Europe/London" },
];

function formatDateTime(iso: string | null | undefined, timezone: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: timezone || "Asia/Shanghai",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(d);
  } catch {
    return d.toLocaleString("zh-CN", { hour12: false });
  }
}

export function WorkflowExecutionSettingsModal({
  session,
  workflow,
  onClose,
}: {
  session: AuthSession;
  workflow: WorkflowItem | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const workflowId = workflow?.workflow_id ?? null;

  const { data: schedules = [], isFetching: loadingSchedules } = useQuery({
    queryKey: ["workflow-schedules", session.tenantId, workflowId, session.principalId],
    queryFn: () => workflowsApi(session).listSchedules(workflowId!),
    enabled: Boolean(workflowId),
    staleTime: 0,
  });

  const primarySchedule: WorkflowScheduleItem | null = useMemo(() => {
    if (!schedules.length) return null;
    const active = schedules.find((s) => s.status === "active");
    if (active) return active;
    const paused = schedules.find((s) => s.status === "paused");
    return paused ?? null;
  }, [schedules]);

  const [mode, setMode] = useState<TriggerMode>("manual");
  const [cronExpr, setCronExpr] = useState("0 9 * * *");
  const [timezone, setTimezone] = useState("Asia/Shanghai");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [previewNextRunAt, setPreviewNextRunAt] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);

  const userTouchedRef = useRef(false);

  // Hydrate initial form values immediately from row summary when opening a workflow.
  useEffect(() => {
    if (!workflow) return;
    userTouchedRef.current = false;
    setError(null);
    setMode(workflow.schedule_status === "active" ? "schedule" : "manual");
    setCronExpr(workflow.cron_expr?.trim() || "0 9 * * *");
    setTimezone(workflow.schedule_timezone?.trim() || "Asia/Shanghai");
    setPreviewNextRunAt(workflow.schedule_status === "active" ? (workflow.next_run_at ?? null) : null);
    setPreviewError(null);
  }, [workflow]);

  // Refine form values once authoritative schedules arrive (unless user already edited).
  useEffect(() => {
    if (!workflow || userTouchedRef.current || loadingSchedules) return;
    if (primarySchedule) {
      setMode(primarySchedule.status === "active" ? "schedule" : "manual");
      if (primarySchedule.cron_expr) setCronExpr(primarySchedule.cron_expr);
      if (primarySchedule.timezone) setTimezone(primarySchedule.timezone);
      if (primarySchedule.status === "active") {
        setPreviewNextRunAt(primarySchedule.next_run_at);
      }
    }
  }, [workflow, primarySchedule, loadingSchedules]);

  // Live-compute authoritative next_run_at via backend preview endpoint when in schedule mode.
  useEffect(() => {
    if (!workflow || mode !== "schedule") {
      setPreviewError(null);
      setPreviewing(false);
      return;
    }
    const trimmed = cronExpr.trim();
    if (!trimmed) {
      setPreviewNextRunAt(null);
      setPreviewError("请输入 5 位标准 Cron 表达式");
      setPreviewing(false);
      return;
    }

    let cancelled = false;
    setPreviewing(true);
    const timer = window.setTimeout(() => {
      void workflowsApi(session)
        .previewSchedule({ cron_expr: trimmed, timezone })
        .then((res) => {
          if (cancelled) return;
          if (res.valid && res.next_run_at) {
            setPreviewNextRunAt(res.next_run_at);
            setPreviewError(null);
          } else {
            setPreviewNextRunAt(null);
            setPreviewError(res.error || "Cron 表达式无效");
          }
        })
        .catch(() => {
          if (cancelled) return;
          setPreviewNextRunAt(null);
          setPreviewError("无法校验 Cron 表达式");
        })
        .finally(() => {
          if (!cancelled) setPreviewing(false);
        });
    }, 220);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [workflow, mode, cronExpr, timezone, session]);

  const lastRunIso =
    primarySchedule?.last_run_at ?? workflow?.schedule_last_run_at ?? workflow?.latest_run_at ?? null;
  const lastRunLabel = formatDateTime(lastRunIso, timezone) || "暂无执行记录";

  const nextRunIso =
    mode === "schedule"
      ? (previewNextRunAt ??
        (primarySchedule?.status === "active" &&
        primarySchedule.cron_expr === cronExpr.trim() &&
        primarySchedule.timezone === timezone
          ? primarySchedule.next_run_at
          : null))
      : null;
  const nextRunLabel =
    mode === "manual"
      ? "仅手动触发"
      : previewing
        ? "计算中…"
        : previewError
          ? "表达式无效"
          : formatDateTime(nextRunIso, timezone) || "保存后计算";

  const canSave =
    !saving &&
    Boolean(workflow) &&
    (mode === "manual" || (cronExpr.trim().length > 0 && !previewError && !previewing));

  const handleSave = async () => {
    if (!workflow || !canSave) return;
    setSaving(true);
    setError(null);
    const api = workflowsApi(session);
    try {
      if (mode === "manual") {
        // Cancel active/paused schedules via PATCH (200 JSON) so the workflow cleanly returns to manual mode.
        const targets = schedules.filter((s) => s.status === "active" || s.status === "paused");
        for (const s of targets) {
          await api.updateSchedule(s.schedule_id, { status: "cancelled" });
        }
        if (targets.length === 0 && workflow.schedule_id) {
          await api.updateSchedule(workflow.schedule_id, { status: "cancelled" });
        }
      } else {
        const cleanCron = cronExpr.trim();
        const reusable = primarySchedule && (primarySchedule.status === "active" || primarySchedule.status === "paused")
          ? primarySchedule
          : null;
        if (reusable) {
          await api.updateSchedule(reusable.schedule_id, {
            status: "active",
            cron_expr: cleanCron,
            timezone,
          });
        } else {
          await api.createSchedule(workflow.workflow_id, {
            name: `${workflow.name} 定时执行`,
            schedule_type: "cron",
            cron_expr: cleanCron,
            timezone,
          });
        }
      }

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflow.workflow_id] }),
        queryClient.invalidateQueries({ queryKey: ["workflow-schedules", session.tenantId, workflow.workflow_id] }),
      ]);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存执行设置失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={Boolean(workflow)}
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <DialogContent
        finalFocus={false}
        data-testid="workflow-execution-settings-modal"
        className="gap-0 overflow-hidden rounded-2xl p-0 sm:max-w-[460px]"
      >
        <DialogHeader className="border-b border-border/60 px-5 pt-5 pb-3.5">
          <DialogTitle className="text-[15px] font-semibold">执行设置</DialogTitle>
          <DialogDescription className="truncate text-xs text-muted-foreground">
            {workflow?.name ?? ""}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 px-5 py-4">
          {/* Capsule Mode Switch */}
          <div className="space-y-1.5">
            <span className="block text-xs font-medium text-foreground">执行方式</span>
            <div
              role="radiogroup"
              aria-label="执行方式"
              data-testid="workflow-execution-mode-toggle"
              className="grid grid-cols-2 rounded-full border border-border/70 bg-muted/60 p-1"
            >
              <button
                type="button"
                role="radio"
                aria-checked={mode === "manual"}
                data-testid="execution-mode-manual"
                onClick={() => {
                  userTouchedRef.current = true;
                  setMode("manual");
                  setError(null);
                }}
                className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-full py-1.5 text-xs font-medium transition-all ${
                  mode === "manual"
                    ? "bg-foreground text-background shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Play className="size-3.5" />
                手动触发
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={mode === "schedule"}
                data-testid="execution-mode-schedule"
                onClick={() => {
                  userTouchedRef.current = true;
                  setMode("schedule");
                  setError(null);
                }}
                className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-full py-1.5 text-xs font-medium transition-all ${
                  mode === "schedule"
                    ? "bg-foreground text-background shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Clock className="size-3.5" />
                定时任务
              </button>
            </div>
          </div>

          {/* Cron Settings (Scheduled Mode) */}
          {mode === "schedule" && (
            <div className="space-y-3" data-testid="execution-cron-section">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <label htmlFor="wf-exec-cron" className="text-xs font-medium text-foreground">
                    Cron 表达式
                  </label>
                  <span className="font-mono text-[10.5px] text-muted-foreground">分 时 日 月 周</span>
                </div>
                <div className="relative">
                  <input
                    id="wf-exec-cron"
                    type="text"
                    aria-label="Cron 表达式"
                    data-testid="execution-cron-input"
                    value={cronExpr}
                    onChange={(e) => {
                      userTouchedRef.current = true;
                      setCronExpr(e.target.value);
                      setError(null);
                    }}
                    placeholder="0 9 * * *"
                    spellCheck={false}
                    className="h-9 w-full rounded-xl border border-border bg-background pr-8 pl-3 font-mono text-xs text-foreground outline-none transition-colors focus:border-foreground/45"
                  />
                  <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2">
                    {previewing ? (
                      <Loader2 className="size-3.5 animate-spin text-muted-foreground" />
                    ) : previewError ? (
                      <AlertCircle className="size-3.5 text-destructive" />
                    ) : previewNextRunAt ? (
                      <CheckCircle2 className="size-3.5 text-emerald-500" />
                    ) : null}
                  </span>
                </div>
                {previewError && (
                  <p data-testid="execution-cron-error" className="text-[11px] text-destructive">
                    {previewError}
                  </p>
                )}

                <div className="flex flex-wrap gap-1.5 pt-0.5">
                  {CRON_PRESETS.map((preset) => {
                    const active = cronExpr.trim() === preset.expr;
                    return (
                      <button
                        key={preset.expr}
                        type="button"
                        onClick={() => {
                          userTouchedRef.current = true;
                          setCronExpr(preset.expr);
                          setError(null);
                        }}
                        className={`cursor-pointer rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${
                          active
                            ? "border-foreground/30 bg-foreground text-background"
                            : "border-border/80 bg-background text-muted-foreground hover:border-foreground/30 hover:text-foreground"
                        }`}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-1.5">
                <span className="block text-xs font-medium text-foreground">时区</span>
                <SelectMenu
                  ariaLabel="执行时区"
                  value={timezone}
                  onChange={(v) => {
                    userTouchedRef.current = true;
                    setTimezone(v);
                  }}
                  options={TIMEZONE_OPTIONS}
                  className="h-9 w-full rounded-xl text-xs"
                />
              </div>
            </div>
          )}

          {/* Last & Next Execution Time Summary */}
          <div
            data-testid="workflow-execution-times"
            className="grid grid-cols-2 gap-2.5 rounded-xl border border-border/70 bg-muted/35 p-3"
          >
            <div className="min-w-0 space-y-1">
              <div className="text-[11px] text-muted-foreground">上一次执行</div>
              <div
                data-testid="execution-last-run-time"
                className="truncate text-xs font-medium tabular-nums text-foreground"
                title={lastRunLabel}
              >
                {lastRunLabel}
              </div>
            </div>
            <div className="min-w-0 space-y-1 border-l border-border/60 pl-3">
              <div className="text-[11px] text-muted-foreground">下一次执行</div>
              <div
                data-testid="execution-next-run-time"
                className={`truncate text-xs font-medium tabular-nums ${
                  mode === "schedule" && !previewError
                    ? "text-indigo-600 dark:text-indigo-400"
                    : previewError
                      ? "text-destructive"
                      : "text-muted-foreground"
                }`}
                title={nextRunLabel}
              >
                {nextRunLabel}
              </div>
            </div>
          </div>

          {error && (
            <div
              role="alert"
              className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              {error}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border/60 px-5 py-3.5">
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            className="cursor-pointer rounded-full border border-border px-4 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-45"
          >
            取消
          </button>
          <button
            type="button"
            data-testid="execution-settings-save"
            disabled={!canSave}
            onClick={() => void handleSave()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-foreground px-4 py-1.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {saving && <Loader2 className="size-3.5 animate-spin" />}
            保存设置
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
