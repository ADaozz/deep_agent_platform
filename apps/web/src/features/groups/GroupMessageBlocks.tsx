"use client";

import {
  Bell, BookOpen, Bot, ChevronRight, Columns2, File, Folder, ListChecks, MessageCircle, PlayCircle,
  ShieldCheck, Users, Workflow,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { fileExtension, formatFileSize } from "@/features/knowledge/fileTypeMeta";
import { formatDurationMs } from "@/features/workflows/workflowMetrics";
import { groupsApi, type AuthSession, type GroupMessageBlock, type ResourceBlock } from "@/lib/api";
import { sessionStatus } from "./sessionStatus";

export interface BlockActions {
  onOpenManagedSession?: (conversationId: string, branchId?: string, split?: boolean) => void;
  onOpenResource?: (block: ResourceBlock, split: boolean, signal: AbortSignal) => Promise<void>;
  canSplit?: boolean;
}

export interface BlockSelection {
  selectedBlock?: string;
  selectBlock: (id: string) => void;
}

interface Context extends BlockActions, BlockSelection {
  session: AuthSession;
  groupId: string;
  nodeId: string;
  groupWorkspaceId?: string;
}

const resources = {
  manual_action: [ShieldCheck, "本人操作"],
  execution_session: [Bot, "执行会话"],
  workflow: [Workflow, "工作流"],
  workflow_run: [PlayCircle, "工作流运行"],
  file: [File, "文件"],
  artifact: [File, "产物"],
  knowledge_space: [BookOpen, "知识库"],
  project: [Folder, "项目"],
  group: [Users, "群聊"],
  conversation: [MessageCircle, "会话"],
  attention: [Bell, "待处理"],
  approval: [ShieldCheck, "审批"],
} as const;

const labels = new Map(Object.entries({
  waiting_input: "等待输入", waiting_approval: "待审批", succeeded: "已完成",
  waiting_authorization: "待授权", waiting_dependency: "等待前置任务", waiting_external: "等待外部结果",
  unverified: "待核实", cleanup_pending: "待核实", analysis_ready: "已整理", recovering: "恢复中", preparing: "准备中", executing: "执行中",
  changed: "已变更", invalid: "已失效", partial_success: "部分成功", cancelling: "取消中",
  ready: "就绪", skipped: "已跳过", draft: "草稿", published: "已发布", active: "可用",
  pending: "待处理", open: "待处理", resolved: "已处理",
}));

function ResourceRow({ block, context }: { block: ResourceBlock; context: Context }) {
  const [state, setState] = useState<"ready" | "opening" | "unavailable">("ready");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const { session, groupId, nodeId, onOpenManagedSession, onOpenResource, canSplit } = context;
  const managed = block.type === "execution_session";
  const splittable = managed || block.type === "conversation" || block.type === "group";
  const [Icon, kind] = resources[block.type];
  const meta = sessionStatus(block.status);
  const info = [
    block.reason || block.agent_name || kind,
    block.version,
    block.node_name || block.phase,
    block.progress != null && `${Math.round(block.progress)}%`,
    formatDurationMs(block.duration_ms),
    (block.type === "file" || block.type === "artifact") && (fileExtension(block.title).toUpperCase() || block.content_type),
    block.size_bytes != null && formatFileSize(block.size_bytes),
  ].filter(Boolean).join(" · ");

  async function open(split: boolean) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setState("opening");
    try {
      const fresh = await groupsApi(session).resolveBlock(groupId, nodeId, block, controller.signal, context.groupWorkspaceId);
      if (controller.signal.aborted) return;
      context.selectBlock(block.block_id);
      if (managed && onOpenManagedSession) {
        onOpenManagedSession(fresh.resource.id, fresh.resource.branch_id, split);
      } else if (onOpenResource) {
        await onOpenResource(fresh, split, controller.signal);
      } else {
        throw new Error("资源不可用");
      }
      setState("ready");
    } catch {
      if (!controller.signal.aborted) setState("unavailable");
    } finally {
      request.current = null;
    }
  }

  if (state === "unavailable") return <span role="status" className="text-xs text-muted-foreground">资源不可用</span>;
  return (
    <div className="flex min-w-0 items-center gap-1 rounded-lg border border-border/60 bg-background/60 text-xs">
      <button type="button" aria-label={`打开${block.title}`} title={[block.title, info].join(" · ")}
        data-group-block={block.block_id} aria-current={context.selectedBlock === block.block_id || undefined}
        data-testid={managed ? `group-msg-managed-session-${block.resource.id}` : undefined}
        disabled={state === "opening"} onClick={() => void open(false)}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-lg p-2 text-left hover:bg-muted aria-[current=true]:bg-muted disabled:opacity-60">
        <Icon className="size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium text-foreground">{block.title}</span>
          <span className="mt-0.5 flex flex-wrap gap-x-1.5 text-[11px] text-muted-foreground">
            <span className={block.reason ? "break-words" : "truncate"}>{info}</span>
            <span className={meta?.textClass}>{meta?.label ?? labels.get(block.status ?? "")}</span>
          </span>
        </span>
      </button>
      {splittable && canSplit && (
        <button type="button" aria-label={`在新分屏中打开${block.title}`} title="在新分屏中打开"
          disabled={state === "opening"} onClick={() => void open(true)}
          className="mr-1 shrink-0 cursor-pointer rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground">
          <Columns2 className="size-3.5" />
        </button>
      )}
    </div>
  );
}

function TaskSummary({ items }: { items: Extract<GroupMessageBlock, { type: "task_group" }>["items"] }) {
  const counts = { 已完成: 0, 已整理: 0, 执行中: 0, 等待: 0, 失败: 0, 部分成功: 0, 待核实: 0, 已取消: 0, 已跳过: 0 };
  for (const item of items) {
    const status = item.type === "error" ? "failed" : item.status;
    if (status === "completed" || status === "succeeded") counts.已完成++;
    else if (status && ["running", "recovering", "preparing", "executing", "cancelling"].includes(status)) counts.执行中++;
    else if (status === "failed" || status === "invalid") counts.失败++;
    else if (status === "unverified" || status === "cleanup_pending") counts.待核实++;
    else if (status === "analysis_ready") counts.已整理++;
    else if (status === "partial_success") counts.部分成功++;
    else if (status === "skipped") counts.已跳过++;
    else if (status === "cancelled") counts.已取消++;
    else counts.等待++;
  }
  return <span className="flex flex-wrap gap-x-2 text-[11px] text-muted-foreground">
    {Object.entries(counts).map(([label, count]) => count > 0 && <span key={label}>{label} {count}</span>)}
  </span>;
}

export function GroupMessageBlocks({ blocks, ...context }: Context & { blocks: GroupMessageBlock[] }) {
  function row(block: Exclude<GroupMessageBlock, { type: "task_group" }>) {
    return block.type === "error"
      ? <span key={block.block_id} className="break-words text-xs text-muted-foreground">{block.title}</span>
      : <ResourceRow key={block.block_id} block={block} context={context} />;
  }
  return (
    <div className="flex w-80 max-w-full flex-col gap-1.5 [&:not(:first-child)]:mt-2">
      {blocks.map(block => block.type !== "task_group" ? row(block) : (
        <details key={block.block_id} data-task-group={block.block_id} className="group/tasks min-w-0">
          <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg py-1 text-xs">
            <ListChecks className="size-4 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium">{block.title}</span>
              <TaskSummary items={block.items} />
            </span>
            <ChevronRight className="size-3.5 shrink-0 text-muted-foreground group-open/tasks:rotate-90" />
          </summary>
          <div className="mt-1 grid gap-1.5">{block.items.map(row)}</div>
        </details>
      ))}
    </div>
  );
}
