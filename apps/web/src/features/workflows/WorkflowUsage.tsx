import { ArrowUpRight, Cable, ChevronDown } from "lucide-react";
import React, { useState } from "react";

import type { WorkflowExternalUsage, WorkflowItem, WorkflowListItem } from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";
import { applicationLabel, callVersion, environmentLabel, isOtherVersion } from "./workflowList";
import { workflowStatusMeta } from "./workflowRunStatus";

export function WorkflowUsage({
  workflow, calls, showLatest, onOpen,
}: {
  workflow: WorkflowListItem;
  calls: WorkflowExternalUsage[];
  showLatest: boolean;
  onOpen: (runId: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  if (!calls.length) return null;
  const visible = expanded ? calls : calls.slice(0, 1);
  return (
    <div className="mt-1.5 space-y-1 text-[11.5px]" onClick={e => e.stopPropagation()}>
      {visible.map((call, index) => {
        const running = !showLatest && call.active_count > 0;
        const status = running
          ? [
              call.active_count > call.waiting_count && `${call.active_count - call.waiting_count} 执行中`,
              call.waiting_count > 0 && `${call.waiting_count} 待处理`,
            ].filter(Boolean).join(" · ")
          : call.latest_status === "COMPLETED"
            ? "最近运行已结束"
            : `最近${workflowStatusMeta(call.latest_status).label}`;
        return (
          <div key={call.latest_run_id} className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <button
              type="button"
              title={`查看${running ? "进行中" : "最近"}的外部调用 · ${call.version_ref || callVersion(call)} · 最近调用于${formatRelativeActivity(call.latest_at)}`}
              className="inline-flex min-w-0 max-w-full cursor-pointer flex-wrap items-center gap-x-1.5 gap-y-1 rounded text-left text-muted-foreground hover:text-foreground"
              onClick={() => onOpen(running && call.active_run_id ? call.active_run_id : call.latest_run_id)}
            >
              <Cable aria-hidden="true" className="size-3.5 shrink-0" />
              <span>外部调用</span>
              <span className="max-w-full truncate font-medium text-foreground">{applicationLabel(call)}</span>
              <span>{environmentLabel(call.environment)}</span>
              <span className="font-mono" title={call.version_ref ?? undefined}>{callVersion(call)}</span>
              {isOtherVersion(workflow, call) && (
                <span className="text-amber-700 dark:text-amber-400">非当前发布版</span>
              )}
              <span className="tabular-nums">{call.run_count} 次</span>
              <span className={running ? "font-medium text-sky-700 dark:text-sky-400" : ""}>{status}</span>
              <ArrowUpRight aria-hidden="true" className="size-3 shrink-0" />
            </button>
            {index === 0 && calls.length > 1 && (
              <button
                type="button"
                className="inline-flex cursor-pointer items-center gap-0.5 rounded-md bg-muted px-1.5 py-0.5 text-muted-foreground hover:text-foreground"
                aria-expanded={expanded}
                aria-label={expanded ? "收起外部调用" : `展开其余 ${calls.length - 1} 组外部调用`}
                onClick={() => setExpanded(value => !value)}
              >
                {expanded ? "收起" : `+${calls.length - 1}`}
                <ChevronDown aria-hidden="true" className={expanded ? "size-3 rotate-180" : "size-3"} />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function WorkflowVersionStatus({ workflow, pending, onOpen }: {
  workflow: WorkflowItem;
  pending: boolean;
  onOpen: (runId: string) => void;
}) {
  const published = workflow.published_version_num;
  const calls = workflow.external_usage ?? [];
  const call = calls[0]; // Active first, then most recently invoked.
  const label = call && [applicationLabel(call), environmentLabel(call.environment), call.version_ref || callVersion(call)].join(" · ");
  return (
    <div className="hidden shrink-0 items-center gap-2 text-[11px] text-muted-foreground lg:flex">
      {published != null && <span className="tabular-nums">已发布 v{published}</span>}
      {call && (
        <button
          type="button"
          disabled={pending}
          aria-label={`查看${call.active_run_id ? "进行中" : "最近"}的外部调用 · ${label}`}
          title={`${label}${calls.length > 1 ? `，另有 ${calls.length - 1} 组调用` : ""}`}
          onClick={() => onOpen(call.active_run_id ?? call.latest_run_id)}
          className="inline-flex cursor-pointer items-center gap-1 rounded bg-muted px-1.5 py-1 hover:text-foreground disabled:opacity-60"
        >
          <Cable aria-hidden="true" className="size-3" />
          <span className="hidden max-w-32 truncate min-[1480px]:inline">{applicationLabel(call)}</span>
          <span className={isOtherVersion(workflow, call) ? "text-amber-700 dark:text-amber-400" : ""}>
            {environmentLabel(call.environment)} {callVersion(call)}
          </span>
          {calls.length > 1 && <span>+{calls.length - 1}</span>}
          <ArrowUpRight aria-hidden="true" className="size-3" />
        </button>
      )}
    </div>
  );
}
