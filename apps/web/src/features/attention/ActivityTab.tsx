"use client";

import { Bot, FileText, Loader2, MessageSquare, Users, Workflow } from "lucide-react";
import React from "react";

import type { ActivityOverview, GroupActivitySummary, StandaloneActivityItem } from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";

function GroupActivityRow({
  group,
  onOpenGroup,
}: {
  group: GroupActivitySummary;
  onOpenGroup: (groupId: string) => void;
}) {
  const pathParts = [group.org_name, group.project_name].filter(Boolean).join(" / ");
  const statParts: string[] = [];
  if (group.session_run_count > 0) statParts.push(`${group.session_run_count} 次会话执行`);
  if (group.workflow_run_count > 0) statParts.push(`${group.workflow_run_count} 次工作流运行`);
  if (group.active_agent_count > 0 && statParts.length < 2) {
    statParts.push(`${group.active_agent_count} 个 Agent 活跃`);
  }
  if (group.new_file_count > 0) statParts.push(`新增 ${group.new_file_count} 份文件`);
  const timeLabel = formatRelativeActivity(group.last_activity_at);

  return (
    <button
      type="button"
      data-testid={`activity-group-${group.group_id}`}
      onClick={() => onOpenGroup(group.group_id)}
      className="flex w-full cursor-pointer flex-col gap-1.5 rounded-xl border border-border/70 bg-background/60 p-3 text-left transition-colors hover:border-foreground/20 hover:bg-muted/50"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[13px] font-medium text-foreground">{group.group_name}</span>
        {timeLabel && (
          <span className="shrink-0 text-[10.5px] tabular-nums text-muted-foreground/80">
            {timeLabel}
          </span>
        )}
      </div>

      {(pathParts || statParts.length > 0) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
          {pathParts && <span className="truncate">{pathParts}</span>}
          {pathParts && statParts.length > 0 && <span aria-hidden="true">·</span>}
          {statParts.length > 0 && <span>{statParts.join(" · ")}</span>}
        </div>
      )}

      {group.latest_message_excerpt && (
        <p className="line-clamp-2 text-[11.5px] leading-snug text-foreground/80">
          {group.latest_sender_name ? `${group.latest_sender_name}：` : ""}
          {group.latest_message_excerpt}
        </p>
      )}

      {group.recent_deliverables.length > 0 && (
        <div className="flex flex-wrap gap-1 pt-0.5">
          {group.recent_deliverables.slice(0, 3).map((d) => (
            <span
              key={d.artifact_id}
              className="inline-flex max-w-[170px] items-center gap-1 rounded-md bg-muted px-1.5 py-0.5 text-[10.5px] text-foreground/85"
            >
              <FileText className="size-3 shrink-0 text-muted-foreground" />
              <span className="truncate">{d.filename}</span>
            </span>
          ))}
        </div>
      )}
    </button>
  );
}

function StandaloneActivityRow({
  item,
  onSelectStandalone,
}: {
  item: StandaloneActivityItem;
  onSelectStandalone: (item: StandaloneActivityItem) => void;
}) {
  const timeLabel = formatRelativeActivity(item.updated_at);
  return (
    <button
      type="button"
      onClick={() => onSelectStandalone(item)}
      className="flex w-full cursor-pointer items-center justify-between gap-2.5 rounded-xl border border-border/65 bg-background/55 px-3 py-2 text-left transition-colors hover:border-foreground/20 hover:bg-muted/50"
    >
      <span className="flex min-w-0 items-center gap-2">
        {item.kind === "workflow" ? (
          <Workflow className="size-3.5 shrink-0 text-muted-foreground" />
        ) : (
          <MessageSquare className="size-3.5 shrink-0 text-muted-foreground" />
        )}
        <span className="min-w-0">
          <span className="block truncate text-xs font-medium text-foreground">{item.title}</span>
          {item.project_name && (
            <span className="block truncate text-[10.5px] text-muted-foreground">{item.project_name}</span>
          )}
        </span>
      </span>
      {timeLabel && (
        <span className="shrink-0 text-[10.5px] tabular-nums text-muted-foreground/80">
          {timeLabel}
        </span>
      )}
    </button>
  );
}

export function ActivityTab({
  overview,
  isLoading,
  isError,
  onOpenGroup,
  onSelectStandalone,
}: {
  overview: ActivityOverview | undefined;
  isLoading: boolean;
  isError: boolean;
  onOpenGroup: (groupId: string) => void;
  onSelectStandalone: (item: StandaloneActivityItem) => void;
}) {
  if (isLoading && !overview) {
    return (
      <div className="flex items-center justify-center gap-2 py-10 text-xs text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
        <span>正在聚合近期动态…</span>
      </div>
    );
  }

  if (isError && !overview) {
    return (
      <div className="py-8 text-center text-xs text-muted-foreground">
        暂时无法获取近期动态
      </div>
    );
  }

  const data = overview ?? {
    window_hours: 24,
    active_group_count: 0,
    session_run_count: 0,
    workflow_run_count: 0,
    new_deliverable_count: 0,
    generated_at: "",
    groups: [],
    recent_items: [],
  };

  const totalExecutions = data.session_run_count + data.workflow_run_count;

  return (
    <div data-testid="attention-activity-panel" className="space-y-3">
      {/* Compact 24h KPI strip (zero AI calls) */}
      <div className="grid grid-cols-3 gap-1.5">
        <div className="rounded-xl border border-border/70 bg-muted/35 px-2.5 py-2">
          <div className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
            <Users className="size-3" />
            <span>活跃群聊</span>
          </div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
            {data.active_group_count}
          </div>
        </div>
        <div className="rounded-xl border border-border/70 bg-muted/35 px-2.5 py-2">
          <div className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
            <Bot className="size-3" />
            <span>任务执行</span>
          </div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
            {totalExecutions}
          </div>
        </div>
        <div className="rounded-xl border border-border/70 bg-muted/35 px-2.5 py-2">
          <div className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
            <FileText className="size-3" />
            <span>新增交付</span>
          </div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
            {data.new_deliverable_count}
          </div>
        </div>
      </div>

      {data.groups.length === 0 && data.recent_items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border/75 py-8 text-center text-xs text-muted-foreground">
          最近 {data.window_hours} 小时暂无新增工作动态
        </div>
      ) : (
        <div className="space-y-2">
          {data.groups.map((grp) => (
            <GroupActivityRow key={grp.group_id} group={grp} onOpenGroup={onOpenGroup} />
          ))}
          {data.recent_items.length > 0 && (
            <div className="space-y-1.5 pt-0.5">
              {data.groups.length > 0 && (
                <div className="px-1 text-[10.5px] font-medium text-muted-foreground">近期独立任务</div>
              )}
              {data.recent_items.map((item) => (
                <StandaloneActivityRow
                  key={`${item.kind}-${item.id}`}
                  item={item}
                  onSelectStandalone={onSelectStandalone}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
