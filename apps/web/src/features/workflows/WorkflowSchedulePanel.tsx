"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Trash2 } from "lucide-react";
import { useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { workflowsApi, type AuthSession, type WorkflowItem, type WorkflowScheduleItem } from "@/lib/api";
import { fieldClass, smallButton } from "./WorkflowFields";

type ScheduleAction = "create" | "delete" | "active" | "paused";

export function WorkflowSchedulePanel({ session, workflow, disabled, onStatus, onBusy }: {
  session: AuthSession;
  workflow: WorkflowItem;
  disabled: boolean;
  onStatus: (message: string | null) => void;
  onBusy: (action: string | null) => void;
}) {
  const [name, setName] = useState("");
  const [preset, setPreset] = useState("weekly");
  const [custom, setCustom] = useState("0 17 * * 5");
  const [timezone, setTimezone] = useState("Asia/Shanghai");
  const query = useQueryClient();
  const id = workflow.workflow_id;

  async function change(action: ScheduleAction, plan?: WorkflowScheduleItem) {
    if (disabled) return;
    const api = workflowsApi(session);
    onBusy("schedule");
    onStatus(null);
    try {
      if (action === "create") {
        // The server validates the schedule before auto-publishing a new draft.
        await api.createSchedule(id, {
          name: name.trim() || `${workflow.name}定时执行`,
          schedule_type: "cron", timezone: timezone.trim(),
          cron_expr: preset === "custom" ? custom.trim() : preset === "daily" ? "0 9 * * *" : "0 17 * * 5",
        });
        setName("");
        onStatus("定时触发已创建");
      } else if (plan) {
        if (action === "delete") await api.deleteSchedule(plan.schedule_id);
        else await api.updateSchedule(plan.schedule_id, { status: action });
      }
      await Promise.all([
        query.invalidateQueries({ queryKey: ["workflow", session.tenantId, id] }),
        query.invalidateQueries({ queryKey: ["workflow-schedules", session.tenantId, id] }),
        query.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
        query.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] }),
      ]);
    } catch (err) {
      onStatus(err instanceof Error ? err.message : "定时任务操作失败");
    } finally {
      onBusy(null);
    }
  }

  return (
    <fieldset className="min-w-0 space-y-3" disabled={disabled}>
      <form onSubmit={e => { e.preventDefault(); void change("create"); }}
        className="flex flex-wrap items-end gap-2 rounded-xl border border-border p-3">
        <label className="min-w-28 flex-1 space-y-1">
          <span className="text-muted-foreground">名称</span>
          <input value={name} onChange={e => setName(e.target.value)} placeholder="例如：每周五周报" className={fieldClass} />
        </label>
        <div className="min-w-32 space-y-1">
          <span className="block text-muted-foreground">周期</span>
          <SelectMenu ariaLabel="定时周期" value={preset} onChange={setPreset} options={[
            { value: "weekly", label: "每周五 17:00" }, { value: "daily", label: "每日 09:00" },
            { value: "custom", label: "自定义 Cron" },
          ]} className="h-8 w-full text-xs" />
        </div>
        {preset === "custom" && (
          <label className="w-32 space-y-1">
            <span className="text-muted-foreground">Cron</span>
            <input value={custom} onChange={e => setCustom(e.target.value)} className={fieldClass} required />
          </label>
        )}
        <label className="w-36 space-y-1">
          <span className="text-muted-foreground">时区</span>
          <input value={timezone} onChange={e => setTimezone(e.target.value)} className={fieldClass} required />
        </label>
        <button type="submit" disabled={disabled}
          className="rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50">
          添加定时
        </button>
      </form>
      {workflow.schedules?.map(plan => {
        const active = plan.status === "active";
        return (
          <div key={plan.schedule_id} className="flex flex-wrap items-center justify-between gap-1 rounded-xl border px-3 py-2">
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <div className="font-medium">{plan.name}</div>
              <div className="text-[11px] text-muted-foreground">
                {plan.cron_expr || plan.schedule_type} · {plan.timezone} · 状态：{active ? "运行中" : plan.status === "paused" ? "已暂停" : "已撤销"}
              </div>
            </div>
            {(active || plan.status === "paused") && (
              <div className="flex shrink-0">
                <button type="button" onClick={() => void change(active ? "paused" : "active", plan)}
                  className={smallButton} title={active ? "暂停" : "恢复"}>
                  {active ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
                </button>
                <button type="button" onClick={() => void change("delete", plan)} className={smallButton} title="删除定时任务">
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
