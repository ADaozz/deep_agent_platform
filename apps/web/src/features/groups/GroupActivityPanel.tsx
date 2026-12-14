"use client";

import {
  AlertCircle,
  Ban,
  Bot,
  CheckCircle2,
  Clock,
  HelpCircle,
  ListFilter,
  Loader2,
  ShieldAlert,
  X,
} from "lucide-react";
import React, { useMemo, useState } from "react";

import { type AgentAvatarTone, getAgentAvatarTone } from "@/features/groups/agentAvatar";
import type { GroupAgentItem, GroupMessageItem, GroupTaskItem, GroupTaskStatus } from "@/lib/api";
import { cn } from "@/lib/utils";

export const ACTIVE_TASK_STATUSES: ReadonlySet<GroupTaskStatus> = new Set([
  "RUNNING",
  "WAITING_APPROVAL",
  "WAITING_INPUT",
]);

const STATUS_META: Record<
  GroupTaskStatus,
  { label: string; dotClass: string; textClass: string; icon: React.ComponentType<{ className?: string }> }
> = {
  RUNNING: {
    label: "运行中",
    dotClass: "bg-sky-500",
    textClass: "text-sky-600 dark:text-sky-400",
    icon: Loader2,
  },
  WAITING_APPROVAL: {
    label: "等待审批",
    dotClass: "bg-amber-500",
    textClass: "text-amber-600 dark:text-amber-400",
    icon: ShieldAlert,
  },
  WAITING_INPUT: {
    label: "等待输入",
    dotClass: "bg-violet-500",
    textClass: "text-violet-600 dark:text-violet-400",
    icon: HelpCircle,
  },
  COMPLETED: {
    label: "已完成",
    dotClass: "bg-emerald-500",
    textClass: "text-emerald-600 dark:text-emerald-400",
    icon: CheckCircle2,
  },
  FAILED: {
    label: "失败",
    dotClass: "bg-rose-500",
    textClass: "text-rose-600 dark:text-rose-400",
    icon: AlertCircle,
  },
  CANCELLED: {
    label: "已取消",
    dotClass: "bg-neutral-400",
    textClass: "text-muted-foreground",
    icon: Ban,
  },
};

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"] as const;

function formatActivityTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatDateGroupLabel(iso: string, now = new Date()): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "更早";
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfTarget = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diffDays = Math.round((startOfToday - startOfTarget) / 86_400_000);
  if (diffDays === 0) return "今天";
  if (diffDays === 1) return "昨天";
  if (diffDays > 1 && diffDays < 7) return WEEKDAYS[d.getDay()];
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

function singleLineExcerpt(text: string, maxLen = 88): string {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  if (!clean) return "";
  return clean.length > maxLen ? `${clean.slice(0, maxLen)}…` : clean;
}

export interface EnrichedGroupActivity {
  task: GroupTaskItem;
  agentKey: string;
  agentName: string;
  agentRemoved: boolean;
  tone: AgentAvatarTone | null;
  summary: string;
  targetNodeId: string | null;
}

export interface GroupActivityPanelProps {
  tasks: GroupTaskItem[];
  agents: GroupAgentItem[];
  messages: GroupMessageItem[];
  agentToneMap: ReadonlyMap<string, AgentAvatarTone>;
  onClose: () => void;
  onSelectActivity: (activity: EnrichedGroupActivity) => void;
}

export function GroupActivityPanel({
  tasks,
  agents,
  messages,
  agentToneMap,
  onClose,
  onSelectActivity,
}: GroupActivityPanelProps) {
  const [filterOpen, setFilterOpen] = useState(false);
  const [selectedAgentKey, setSelectedAgentKey] = useState<string>("all");
  const [selectedStatus, setSelectedStatus] = useState<GroupTaskStatus | "all">("all");

  const agentById = useMemo(() => new Map(agents.map((a) => [a.agent_id, a])), [agents]);
  const msgById = useMemo(() => new Map(messages.map((m) => [m.node_id, m])), [messages]);

  const replyByRunId = useMemo(() => {
    const map = new Map<string, GroupMessageItem>();
    for (const m of messages) {
      if (m.run_id && (m.sender_kind === "agent" || m.role === "assistant")) {
        map.set(m.run_id, m);
      }
    }
    return map;
  }, [messages]);

  const replyByTriggerId = useMemo(() => {
    const map = new Map<string, GroupMessageItem>();
    for (const m of messages) {
      if (m.reply_to_node_id && (m.sender_kind === "agent" || m.role === "assistant")) {
        map.set(m.reply_to_node_id, m);
      }
    }
    return map;
  }, [messages]);

  const enriched = useMemo<EnrichedGroupActivity[]>(() => {
    return tasks.map((task) => {
      const liveAgent = task.owner_agent_id ? agentById.get(task.owner_agent_id) ?? null : null;
      const replyMsg =
        (task.run_id ? replyByRunId.get(task.run_id) : undefined) ??
        (task.trigger_message_id ? replyByTriggerId.get(task.trigger_message_id) : undefined) ??
        null;
      const triggerMsg = task.trigger_message_id ? msgById.get(task.trigger_message_id) ?? null : null;

      const agentRemoved = !liveAgent;
      const agentName = liveAgent?.name || replyMsg?.sender_name || "已移出 Agent";
      const agentKey = liveAgent?.agent_id || replyMsg?.sender_id || "__removed__";
      const tone = liveAgent ? getAgentAvatarTone(liveAgent.agent_id, agentToneMap) : null;

      const summary =
        (task.status === "FAILED" && task.error_message
          ? singleLineExcerpt(task.error_message, 84)
          : "") ||
        singleLineExcerpt(triggerMsg?.content ?? "", 84) ||
        singleLineExcerpt(replyMsg?.content ?? "", 84) ||
        "群组协作任务";

      const targetNodeId = replyMsg?.node_id ?? triggerMsg?.node_id ?? null;

      return {
        task,
        agentKey,
        agentName,
        agentRemoved,
        tone,
        summary,
        targetNodeId,
      };
    });
  }, [tasks, agentById, replyByRunId, replyByTriggerId, msgById, agentToneMap]);

  const activeCount = useMemo(
    () => enriched.filter((item) => ACTIVE_TASK_STATUSES.has(item.task.status)).length,
    [enriched],
  );

  const agentFilterOptions = useMemo(() => {
    const map = new Map<string, { key: string; label: string }>();
    for (const a of agents) {
      map.set(a.agent_id, { key: a.agent_id, label: a.name });
    }
    for (const item of enriched) {
      if (!map.has(item.agentKey)) {
        map.set(item.agentKey, {
          key: item.agentKey,
          label: item.agentRemoved ? `${item.agentName}（已移出）` : item.agentName,
        });
      }
    }
    return Array.from(map.values());
  }, [agents, enriched]);

  const filtered = useMemo(() => {
    return enriched.filter((item) => {
      if (selectedAgentKey !== "all" && item.agentKey !== selectedAgentKey) return false;
      if (selectedStatus !== "all" && item.task.status !== selectedStatus) return false;
      return true;
    });
  }, [enriched, selectedAgentKey, selectedStatus]);

  const activeItems = useMemo(
    () =>
      filtered
        .filter((item) => ACTIVE_TASK_STATUSES.has(item.task.status))
        .sort((a, b) => new Date(b.task.updated_at).getTime() - new Date(a.task.updated_at).getTime()),
    [filtered],
  );

  const historyGroups = useMemo(() => {
    const history = filtered
      .filter((item) => !ACTIVE_TASK_STATUSES.has(item.task.status))
      .sort((a, b) => new Date(b.task.created_at).getTime() - new Date(a.task.created_at).getTime());

    const groups: Array<{ label: string; items: EnrichedGroupActivity[] }> = [];
    for (const item of history) {
      const label = formatDateGroupLabel(item.task.created_at);
      const existing = groups.find((g) => g.label === label);
      if (existing) existing.items.push(item);
      else groups.push({ label, items: [item] });
    }
    return groups;
  }, [filtered]);

  const hasActiveFilter = selectedAgentKey !== "all" || selectedStatus !== "all";

  const renderActivityRow = (item: EnrichedGroupActivity) => {
    const meta = STATUS_META[item.task.status];
    const StatusIcon = meta.icon;
    const isRunning = item.task.status === "RUNNING";
    const timeStr = formatActivityTime(item.task.updated_at || item.task.created_at);

    return (
      <button
        key={item.task.task_id}
        type="button"
        data-testid={`group-activity-item-${item.task.task_id}`}
        onClick={() => onSelectActivity(item)}
        className="group/act flex w-full cursor-pointer items-start gap-2.5 rounded-2xl px-2.5 py-2.5 text-left transition-colors hover:bg-black/[0.045] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:hover:bg-white/[0.06]"
      >
        <span
          className={cn(
            "mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl",
            item.tone
              ? item.tone.avatarClass
              : "bg-neutral-200/80 text-neutral-500 dark:bg-neutral-700/70 dark:text-neutral-300",
          )}
        >
          <Bot className="size-4" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="truncate text-[13px] font-medium text-foreground">{item.agentName}</span>
              {item.agentRemoved && (
                <span className="shrink-0 rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground">
                  已移出
                </span>
              )}
            </div>
            <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground/75">{timeStr}</span>
          </div>

          <p className="mt-0.5 line-clamp-2 text-xs leading-relaxed text-muted-foreground">
            {item.summary}
          </p>

          <div className="mt-1 flex items-center gap-1.5 text-[11px]">
            <StatusIcon
              className={cn("size-3 shrink-0", meta.textClass, isRunning && "animate-spin")}
            />
            <span className={cn("font-medium", meta.textClass)}>{meta.label}</span>
          </div>
        </div>
      </button>
    );
  };

  return (
    <aside
      role="dialog"
      aria-label="群聊活动汇总"
      data-testid="group-activity-panel"
      data-group-activity-panel
      className="flex h-full w-80 max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-3xl border border-black/[0.08] bg-white/95 text-foreground shadow-xl backdrop-blur-xl dark:border-white/[0.09] dark:bg-[#1f1f22]/95"
    >
      {/* Panel Header */}
      <div className="flex items-center justify-between gap-2 px-4 pt-4 pb-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="text-base font-semibold tracking-tight text-foreground">活动</h2>
          {activeCount > 0 && (
            <span
              data-testid="group-activity-active-count"
              className="inline-flex items-center gap-1 rounded-full bg-sky-500/12 px-2 py-0.5 text-[11px] font-medium text-sky-600 dark:bg-sky-400/15 dark:text-sky-400"
            >
              <span className="size-1.5 rounded-full bg-sky-500" />
              {activeCount} 个执行中
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            aria-label="筛选活动"
            aria-expanded={filterOpen}
            data-testid="group-activity-filter-toggle"
            onClick={() => setFilterOpen((v) => !v)}
            className={cn(
              "inline-flex size-7 cursor-pointer items-center justify-center rounded-full transition-colors hover:bg-black/[0.06] dark:hover:bg-white/[0.08]",
              filterOpen || hasActiveFilter
                ? "bg-black/[0.06] text-foreground dark:bg-white/[0.1]"
                : "text-muted-foreground",
            )}
          >
            <ListFilter className="size-4" />
          </button>
          <button
            type="button"
            aria-label="关闭活动面板"
            onClick={onClose}
            className="inline-flex size-7 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-black/[0.06] hover:text-foreground dark:hover:bg-white/[0.08]"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      {/* Collapsible Filter Controls (collapsed by default) */}
      {filterOpen && (
        <div
          data-testid="group-activity-filters"
          className="mx-3 mb-2 space-y-2 rounded-2xl bg-black/[0.035] p-2.5 text-xs dark:bg-white/[0.05]"
        >
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="block text-[10px] font-medium text-muted-foreground">按 Agent</span>
              <select
                aria-label="按 Agent 筛选"
                value={selectedAgentKey}
                onChange={(e) => setSelectedAgentKey(e.target.value)}
                className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none"
              >
                <option value="all">全部 Agent</option>
                {agentFilterOptions.map((opt) => (
                  <option key={opt.key} value={opt.key}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="block text-[10px] font-medium text-muted-foreground">按状态</span>
              <select
                aria-label="按状态筛选"
                value={selectedStatus}
                onChange={(e) => setSelectedStatus(e.target.value as GroupTaskStatus | "all")}
                className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none"
              >
                <option value="all">全部状态</option>
                <option value="RUNNING">运行中</option>
                <option value="WAITING_APPROVAL">等待审批</option>
                <option value="WAITING_INPUT">等待输入</option>
                <option value="COMPLETED">已完成</option>
                <option value="FAILED">失败</option>
                <option value="CANCELLED">已取消</option>
              </select>
            </label>
          </div>
          {hasActiveFilter && (
            <button
              type="button"
              onClick={() => {
                setSelectedAgentKey("all");
                setSelectedStatus("all");
              }}
              className="text-[11px] font-medium text-sky-600 hover:underline dark:text-sky-400"
            >
              重置筛选
            </button>
          )}
        </div>
      )}

      {/* Activity Feed */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {activeItems.length === 0 && historyGroups.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-14 text-center text-xs text-muted-foreground">
            <Clock className="mb-2 size-6 opacity-35" />
            <p>{hasActiveFilter ? "没有符合筛选条件的活动" : "暂无 Agent 执行活动"}</p>
          </div>
        ) : (
          <div className="space-y-3">
            {activeItems.length > 0 && (
              <section aria-label="正在执行">
                <div className="px-2.5 pb-1 text-[11px] font-semibold text-muted-foreground">
                  正在执行
                </div>
                <div className="space-y-0.5">{activeItems.map(renderActivityRow)}</div>
              </section>
            )}

            {historyGroups.map((group) => (
              <section key={group.label} aria-label={group.label}>
                <div className="px-2.5 pb-1 text-[11px] font-semibold text-muted-foreground">
                  {group.label}
                </div>
                <div className="space-y-0.5">{group.items.map(renderActivityRow)}</div>
              </section>
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}
