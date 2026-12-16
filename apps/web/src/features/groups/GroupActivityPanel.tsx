"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  ArrowUpRight,
  Ban,
  Bot,
  Check,
  CheckCircle2,
  Clock,
  CornerDownRight,
  Ellipsis,
  FileSearch,
  HelpCircle,
  ListFilter,
  Loader2,
  PauseCircle,
  ShieldAlert,
} from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

import { useDismiss } from "@/components/ui/useDismiss";
import { type AgentAvatarTone, getAgentAvatarTone } from "@/features/groups/agentAvatar";
import { ReplyActionIcon } from "@/features/groups/GroupReplyQuote";
import {
  type AuthSession,
  type GroupAgentItem,
  type GroupMessageItem,
  type GroupTaskItem,
  type GroupTaskStatus,
  type GroupTaskTraceDetail,
  type ManagedSessionItem,
  type ManagedSessionStatus,
  groupsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import { ACTIVE_TASK_STATUSES, groupKeys } from "./groupFeed";

const STATUS_META: Record<
  GroupTaskStatus,
  { label: string; textClass: string; icon: React.ComponentType<{ className?: string }> }
> = {
  QUEUED: {
    label: "排队中",
    textClass: "text-sky-600 dark:text-sky-400",
    icon: Loader2,
  },
  RUNNING: {
    label: "执行中",
    textClass: "text-sky-600 dark:text-sky-400",
    icon: Loader2,
  },
  WAITING_APPROVAL: {
    label: "等待审批",
    textClass: "text-amber-600 dark:text-amber-400",
    icon: ShieldAlert,
  },
  WAITING_INPUT: {
    label: "等待输入",
    textClass: "text-violet-600 dark:text-violet-400",
    icon: HelpCircle,
  },
  COMPLETED: {
    label: "已完成",
    textClass: "text-emerald-600 dark:text-emerald-400",
    icon: CheckCircle2,
  },
  FAILED: {
    label: "失败",
    textClass: "text-rose-600 dark:text-rose-400",
    icon: AlertCircle,
  },
  CANCELLED: {
    label: "已取消",
    textClass: "text-muted-foreground",
    icon: Ban,
  },
};

const SESSION_STATUS_META: Record<
  ManagedSessionStatus,
  { label: string; textClass: string; icon: React.ComponentType<{ className?: string }>; spin?: boolean }
> = {
  idle: { label: "待命", textClass: "text-muted-foreground", icon: Clock },
  running: { label: "执行中", textClass: "text-sky-600 dark:text-sky-400", icon: Loader2, spin: true },
  waiting: { label: "等待处理", textClass: "text-violet-600 dark:text-violet-400", icon: HelpCircle },
  paused: { label: "已暂停", textClass: "text-amber-600 dark:text-amber-400", icon: PauseCircle },
  completed: { label: "已完成", textClass: "text-emerald-600 dark:text-emerald-400", icon: CheckCircle2 },
  cancelled: { label: "已取消", textClass: "text-muted-foreground", icon: Ban },
  failed: { label: "失败", textClass: "text-rose-600 dark:text-rose-400", icon: AlertCircle },
};

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"] as const;

function formatActivityTime(iso?: string | null): string {
  if (!iso) return "";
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

/**
 * Derive a concise task title from the triggering message (stripping leading @mentions),
 * ensuring the task title is the primary label rather than duplicating the Agent name.
 */
function deriveTaskTitle(triggerContent: string, replyContent: string): string {
  const stripped = (triggerContent || "")
    .replace(/^(?:@[A-Za-z0-9_\u4e00-\u9fff-]+\s*)+/, "")
    .replace(/\s+/g, " ")
    .trim();
  if (stripped) {
    return stripped.length > 34 ? `${stripped.slice(0, 34)}…` : stripped;
  }
  const replyLead = (replyContent || "").replace(/\s+/g, " ").trim();
  if (replyLead) {
    return replyLead.length > 34 ? `${replyLead.slice(0, 34)}…` : replyLead;
  }
  return "群组协作任务";
}

/**
 * Strict 3-tier summary priority:
 * 1. Latest real execution progress (ActivitySummaryUpdated / RunTrace) or final result summary.
 * 2. Explicit failure reason, waiting approval, or waiting input state.
 * 3. Fallback to original task description only when no execution summary exists yet.
 */
function resolveActivitySummary(
  task: GroupTaskItem,
  triggerContent: string,
  replyContent: string,
): string {
  const realSummary = (task.latest_summary || "").trim();
  if (realSummary) return singleLineExcerpt(realSummary, 100);
  if (task.status === "COMPLETED" && replyContent.trim()) {
    return singleLineExcerpt(replyContent, 100);
  }
  if (task.status === "FAILED") {
    return singleLineExcerpt(task.error_message || "执行失败", 100);
  }
  if (task.status === "WAITING_APPROVAL") return "等待审批确认后继续执行";
  if (task.status === "WAITING_INPUT") return "等待补充信息后继续执行";
  if (task.status === "CANCELLED") return "任务已取消";
  const fallback = singleLineExcerpt(triggerContent, 100);
  return fallback || "正在准备执行";
}

export interface EnrichedGroupActivity {
  task: GroupTaskItem;
  taskTitle: string;
  agentKey: string;
  agentName: string;
  agentRemoved: boolean;
  tone: AgentAvatarTone | null;
  summary: string;
  targetMessage: GroupMessageItem | null;
  targetNodeId: string | null;
}

export interface GroupActivityPanelProps {
  session: AuthSession;
  groupId: string;
  tasks: GroupTaskItem[];
  managedSessions?: ManagedSessionItem[];
  hasMore?: boolean;
  loadingMore?: boolean;
  onLoadMore?: () => void;
  agents: GroupAgentItem[];
  messages: GroupMessageItem[];
  agentToneMap: ReadonlyMap<string, AgentAvatarTone>;
  onJumpToMessage: (nodeId: string) => void;
  onReplyToMessage: (msg: GroupMessageItem) => void;
  onInspectRun?: (runId: string) => void;
  onOpenManagedSession?: (conversationId: string, branchId?: string) => void;
}

export function GroupActivityPanel({
  session,
  groupId,
  tasks,
  managedSessions = [],
  hasMore = false,
  loadingMore = false,
  onLoadMore,
  agents,
  messages,
  agentToneMap,
  onJumpToMessage,
  onReplyToMessage,
  onInspectRun,
  onOpenManagedSession,
}: GroupActivityPanelProps) {
  const [filterOpen, setFilterOpen] = useState(false);
  const [selectedAgentKey, setSelectedAgentKey] = useState<string>("all");
  const [selectedStatus, setSelectedStatus] = useState<GroupTaskStatus | "all">("all");
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [detailMoreOpen, setDetailMoreOpen] = useState(false);

  const listScrollRef = useRef<HTMLDivElement>(null);
  const savedScrollTopRef = useRef(0);

  useDismiss(detailMoreOpen, "[data-activity-detail-menu]", () => setDetailMoreOpen(false));

  // Reset detail selection when switching groups.
  useEffect(() => {
    setSelectedTaskId(null);
    setDetailMoreOpen(false);
    savedScrollTopRef.current = 0;
  }, [groupId]);

  // Restore saved scroll position when returning from Detail View to List View.
  useEffect(() => {
    if (selectedTaskId === null && listScrollRef.current) {
      listScrollRef.current.scrollTop = savedScrollTopRef.current;
    }
  }, [selectedTaskId]);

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

      const triggerContent = triggerMsg?.content ?? "";
      const replyContent = replyMsg?.content ?? "";
      const taskTitle = deriveTaskTitle(triggerContent, replyContent);
      const summary = resolveActivitySummary(task, triggerContent, replyContent);
      const targetMessage = replyMsg ?? triggerMsg ?? null;

      return {
        task,
        taskTitle,
        agentKey,
        agentName,
        agentRemoved,
        tone,
        summary,
        targetMessage,
        targetNodeId: targetMessage?.node_id ?? null,
      };
    });
  }, [tasks, agentById, replyByRunId, replyByTriggerId, msgById, agentToneMap]);

  const selectedActivity = useMemo(
    () => (selectedTaskId ? enriched.find((item) => item.task.task_id === selectedTaskId) ?? null : null),
    [enriched, selectedTaskId],
  );

  const selectedIsActive = selectedActivity
    ? ACTIVE_TASK_STATUSES.has(selectedActivity.task.status)
    : false;

  const { data: traceDetail, isLoading: traceLoading } = useQuery<GroupTaskTraceDetail>({
    queryKey: [...groupKeys(session, groupId).trace, selectedTaskId],
    queryFn: () => groupsApi(session).taskTrace(groupId, selectedTaskId!),
    enabled: Boolean(selectedTaskId),
    refetchInterval: selectedIsActive ? 2000 : false,
  });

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
      .sort((a, b) => new Date(b.task.updated_at).getTime() - new Date(a.task.updated_at).getTime());

    const groups: Array<{ label: string; items: EnrichedGroupActivity[] }> = [];
    for (const item of history) {
      const label = formatDateGroupLabel(item.task.updated_at || item.task.created_at);
      const existing = groups.find((g) => g.label === label);
      if (existing) existing.items.push(item);
      else groups.push({ label, items: [item] });
    }
    return groups;
  }, [filtered]);

  const filteredManagedSessions = useMemo(() => {
    return managedSessions.filter((s) => {
      if (selectedAgentKey !== "all" && (s.manager_agent_id || "__removed__") !== selectedAgentKey) {
        return false;
      }
      if (selectedStatus !== "all") {
        const statusMatch: Record<GroupTaskStatus, ManagedSessionStatus[]> = {
          QUEUED: ["running"],
          RUNNING: ["running"],
          WAITING_APPROVAL: ["waiting"],
          WAITING_INPUT: ["waiting"],
          COMPLETED: ["completed", "idle"],
          FAILED: ["failed"],
          CANCELLED: ["cancelled"],
        };
        if (!statusMatch[selectedStatus]?.includes(s.session_status)) return false;
      }
      return true;
    });
  }, [managedSessions, selectedAgentKey, selectedStatus]);

  const hasActiveFilter = selectedAgentKey !== "all" || selectedStatus !== "all";

  const handleOpenDetail = (taskId: string) => {
    if (listScrollRef.current) {
      savedScrollTopRef.current = listScrollRef.current.scrollTop;
    }
    setDetailMoreOpen(false);
    setSelectedTaskId(taskId);
  };

  const handleBackToList = () => {
    setDetailMoreOpen(false);
    setSelectedTaskId(null);
  };

  const renderListRow = (item: EnrichedGroupActivity) => {
    const meta = STATUS_META[item.task.status];
    const StatusIcon = meta.icon;
    const isRunning = item.task.status === "RUNNING";
    const timeStr = formatActivityTime(item.task.updated_at || item.task.created_at);

    return (
      <button
        key={item.task.task_id}
        type="button"
        data-testid={`group-activity-item-${item.task.task_id}`}
        onClick={() => handleOpenDetail(item.task.task_id)}
        className="flex w-full cursor-pointer items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-black/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/50 dark:hover:bg-white/[0.05]"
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
          <div className="flex items-baseline justify-between gap-2">
            <span className="truncate text-[13px] font-medium text-foreground">{item.taskTitle}</span>
            <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground/70">{timeStr}</span>
          </div>

          <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <span className="truncate">{item.agentName}</span>
            {item.agentRemoved && <span className="shrink-0 opacity-75">· 已移出</span>}
            <span className="opacity-40">·</span>
            <span className={cn("inline-flex shrink-0 items-center gap-1 font-medium", meta.textClass)}>
              <StatusIcon className={cn("size-3", isRunning && "animate-spin")} />
              {meta.label}
            </span>
          </div>

          <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted-foreground/90">
            {item.summary}
          </p>
        </div>
      </button>
    );
  };

  // Detail View inside the same floating panel
  if (selectedActivity) {
    const meta = STATUS_META[selectedActivity.task.status];
    const StatusIcon = meta.icon;
    const isRunning = selectedActivity.task.status === "RUNNING";
    const steps = traceDetail?.steps ?? [];
    const detailSummary =
      (traceDetail?.latest_summary || "").trim() || selectedActivity.summary;

    return (
      <aside
        role="dialog"
        aria-label="活动详情"
        data-testid="group-activity-panel"
        data-view="detail"
        data-group-activity-panel
        className="animate-in fade-in-0 zoom-in-95 duration-150 flex max-h-[min(640px,calc(100dvh-7.5rem))] w-[360px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-3xl border border-black/[0.08] bg-white/95 text-foreground shadow-xl backdrop-blur-xl dark:border-white/[0.09] dark:bg-[#1f1f22]/95"
      >
        {/* Detail Header: Back, Quote Reply, More Actions */}
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-black/[0.06] px-3 py-2.5 dark:border-white/[0.07]">
          <button
            type="button"
            aria-label="返回活动列表"
            data-testid="group-activity-back"
            onClick={handleBackToList}
            className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.07]"
          >
            <ArrowLeft className="size-3.5" />
            <span>活动</span>
          </button>

          <div className="relative flex items-center gap-1" data-activity-detail-menu>
            {selectedActivity.targetMessage && (
              <button
                type="button"
                title="引用回复"
                aria-label="引用回复关联消息"
                data-testid="group-activity-reply"
                onClick={() => onReplyToMessage(selectedActivity.targetMessage!)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.07]"
              >
                <ReplyActionIcon className="size-3.5" />
              </button>
            )}

            <button
              type="button"
              title="更多操作"
              aria-label="活动更多操作"
              aria-expanded={detailMoreOpen}
              data-testid="group-activity-detail-more"
              onClick={() => setDetailMoreOpen((v) => !v)}
              className="inline-flex size-7 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.07]"
            >
              <Ellipsis className="size-4" />
            </button>

            {detailMoreOpen && (
              <div
                role="menu"
                aria-label="活动操作菜单"
                className="absolute top-full right-0 z-40 mt-1 w-44 rounded-2xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
              >
                {selectedActivity.targetNodeId && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setDetailMoreOpen(false);
                      onJumpToMessage(selectedActivity.targetNodeId!);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left hover:bg-muted"
                  >
                    <CornerDownRight className="size-3.5 text-muted-foreground" />
                    <span>定位关联消息</span>
                  </button>
                )}
                {selectedActivity.task.run_id && onInspectRun && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setDetailMoreOpen(false);
                      onInspectRun(selectedActivity.task.run_id!);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left hover:bg-muted"
                  >
                    <FileSearch className="size-3.5 text-muted-foreground" />
                    <span>查看完整执行记录</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Scrollable Detail Body */}
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3.5">
          {/* Task Identity */}
          <div className="flex items-start gap-3">
            <span
              className={cn(
                "flex size-10 shrink-0 items-center justify-center rounded-2xl",
                selectedActivity.tone
                  ? selectedActivity.tone.avatarClass
                  : "bg-neutral-200/80 text-neutral-500 dark:bg-neutral-700/70 dark:text-neutral-300",
              )}
            >
              <Bot className="size-5" />
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="text-sm font-semibold leading-snug text-foreground">
                {selectedActivity.taskTitle}
              </h3>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                <span>{selectedActivity.agentName}</span>
                {selectedActivity.agentRemoved && <span>· 已移出</span>}
                <span className="opacity-40">·</span>
                <span className={cn("inline-flex items-center gap-1 font-medium", meta.textClass)}>
                  <StatusIcon className={cn("size-3.5", isRunning && "animate-spin")} />
                  {meta.label}
                </span>
              </div>
            </div>
          </div>

          {/* Execution Summary */}
          <div className="mt-4 border-t border-black/[0.06] pt-3.5 dark:border-white/[0.07]">
            <div className="text-[11px] font-medium text-muted-foreground">执行摘要</div>
            <p className="mt-1 text-xs leading-relaxed text-foreground/90">{detailSummary}</p>
          </div>

          {/* Chronological Progress Timeline */}
          <div className="mt-4 border-t border-black/[0.06] pt-3.5 dark:border-white/[0.07]">
            <div className="mb-2.5 text-[11px] font-medium text-muted-foreground">进度</div>
            {traceLoading ? (
              <div className="flex items-center gap-2 py-4 text-xs text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" />
                <span>加载执行进度…</span>
              </div>
            ) : steps.length === 0 ? (
              <p
                data-testid="group-activity-empty-trace"
                className="py-3 text-xs text-muted-foreground"
              >
                暂无详细执行记录
              </p>
            ) : (
              <ol data-testid="group-activity-timeline" className="relative space-y-3 pl-5">
                <span
                  aria-hidden="true"
                  className="absolute top-1.5 bottom-1.5 left-[7px] w-px bg-black/[0.08] dark:bg-white/[0.1]"
                />
                {steps.map((step) => {
                  const st = step.status.toLowerCase();
                  const stepRunning = st === "running" || st === "in_progress";
                  const stepFailed = st === "failed" || st === "error";
                  const stepWaiting = st === "waiting_approval" || st === "waiting_input";
                  return (
                    <li key={step.id} className="relative flex items-start justify-between gap-2 text-xs">
                      <span
                        className={cn(
                          "absolute top-0.5 -left-5 flex size-4 items-center justify-center rounded-full bg-white dark:bg-[#1f1f22]",
                          stepRunning
                            ? "text-sky-500"
                            : stepFailed
                              ? "text-rose-500"
                              : stepWaiting
                                ? "text-amber-500"
                                : "text-emerald-500",
                        )}
                      >
                        {stepRunning ? (
                          <Loader2 className="size-3.5 animate-spin" />
                        ) : stepFailed ? (
                          <AlertCircle className="size-3.5" />
                        ) : stepWaiting ? (
                          <ShieldAlert className="size-3.5" />
                        ) : (
                          <Check className="size-3.5" strokeWidth={2.2} />
                        )}
                      </span>
                      <span className="min-w-0 flex-1 leading-relaxed text-foreground/90">
                        {step.summary}
                      </span>
                      {step.timestamp && (
                        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/70">
                          {formatActivityTime(step.timestamp)}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ol>
            )}
          </div>
        </div>
      </aside>
    );
  }

  // List View
  return (
    <aside
      role="dialog"
      aria-label="群聊活动汇总"
      data-testid="group-activity-panel"
      data-view="list"
      data-group-activity-panel
      className="animate-in fade-in-0 zoom-in-95 duration-150 flex max-h-[min(640px,calc(100dvh-7.5rem))] w-[360px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-3xl border border-black/[0.08] bg-white/95 text-foreground shadow-xl backdrop-blur-xl dark:border-white/[0.09] dark:bg-[#1f1f22]/95"
    >
      {/* Minimal Dot-style Header: Title + Filter Icon Only */}
      <div className="flex shrink-0 items-center justify-between gap-2 px-4 pt-3.5 pb-2">
        <h2 className="text-base font-semibold tracking-tight text-foreground">活动</h2>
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
                <option value="RUNNING">执行中</option>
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

      {/* Scrollable Activity List */}
      <div ref={listScrollRef} className="min-h-0 flex-1 overflow-y-auto pb-2">
        {filteredManagedSessions.length === 0 && activeItems.length === 0 && historyGroups.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-center text-xs text-muted-foreground">
            <Clock className="mb-2 size-6 opacity-35" />
            <p>{hasActiveFilter ? "没有符合筛选条件的活动" : "暂无 Agent 执行活动"}</p>
          </div>
        ) : (
          <div>
            {filteredManagedSessions.length > 0 && (
              <section aria-label="角色托管会话" data-testid="group-activity-managed-sessions">
                <div className="px-4 pt-2 pb-1 text-[11px] font-medium text-muted-foreground">
                  托管会话（{filteredManagedSessions.length}）
                </div>
                <div className="divide-y divide-black/[0.05] dark:divide-white/[0.06]">
                  {filteredManagedSessions.map((sess) => {
                    const sm = SESSION_STATUS_META[sess.session_status] ?? SESSION_STATUS_META.idle;
                    const SIcon = sm.icon;
                    const tone = sess.manager_agent_id ? getAgentAvatarTone(sess.manager_agent_id, agentToneMap) : null;
                    const timeStr = formatActivityTime(sess.updated_at || sess.created_at);
                    return (
                      <button
                        key={sess.conversation_id}
                        type="button"
                        data-testid={`group-managed-session-${sess.conversation_id}`}
                        onClick={() => onOpenManagedSession?.(sess.conversation_id, sess.branch_id)}
                        className="flex w-full cursor-pointer items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-black/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/50 dark:hover:bg-white/[0.05]"
                      >
                        <span
                          className={cn(
                            "mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl",
                            tone
                              ? tone.avatarClass
                              : "bg-neutral-200/80 text-neutral-500 dark:bg-neutral-700/70 dark:text-neutral-300",
                          )}
                        >
                          <Bot className="size-4" />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-[13px] font-medium text-foreground">{sess.title}</span>
                            <span className="inline-flex shrink-0 items-center gap-0.5 text-[11px] tabular-nums text-muted-foreground/70">
                              {timeStr}
                              <ArrowUpRight className="size-3 opacity-60" />
                            </span>
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                            <span className="truncate">{sess.agent_name}</span>
                            <span className="opacity-40">·</span>
                            <span className={cn("inline-flex shrink-0 items-center gap-1 font-medium", sm.textClass)}>
                              <SIcon className={cn("size-3", sm.spin && "animate-spin")} />
                              {sm.label}
                            </span>
                            {sess.control_owner === "user" && (
                              <>
                                <span className="opacity-40">·</span>
                                <span className="font-medium text-foreground/80">已接管</span>
                              </>
                            )}
                          </div>
                          {sess.last_summary && (
                            <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted-foreground/90">
                              {sess.last_summary}
                            </p>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>
            )}

            {activeItems.length > 0 && (
              <section aria-label="正在执行">
                <div className="px-4 pt-2 pb-1 text-[11px] font-medium text-muted-foreground">
                  正在执行（{activeItems.length}）
                </div>
                <div className="divide-y divide-black/[0.05] dark:divide-white/[0.06]">
                  {activeItems.map(renderListRow)}
                </div>
              </section>
            )}

            {historyGroups.map((group) => (
              <section key={group.label} aria-label={group.label}>
                <div className="px-4 pt-2.5 pb-1 text-[11px] font-medium text-muted-foreground">
                  {group.label}
                </div>
                <div className="divide-y divide-black/[0.05] dark:divide-white/[0.06]">
                  {group.items.map(renderListRow)}
                </div>
              </section>
            ))}

            {hasMore && onLoadMore && (
              <div className="px-4 pt-2 pb-1">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={onLoadMore}
                  className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-black/[0.04] hover:text-foreground disabled:opacity-50 dark:hover:bg-white/[0.06]"
                >
                  {loadingMore && <Loader2 className="size-3.5 animate-spin" />}
                  <span>{loadingMore ? "加载中…" : "加载更多历史活动"}</span>
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
