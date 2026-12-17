"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Archive,
  ArchiveRestore,
  ArrowRight,
  Clock,
  Crosshair,
  FileText,
  GitBranch,
  GitFork,
  Layers,
  Link2,
  Loader2,
  Pencil,
  X,
} from "lucide-react";
import React, { useState } from "react";

import { Button } from "@/components/ui/button";
import { fetchMessages, type AuthSession, type BranchItem } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  branchDisplayName,
  endpointNodeId,
  formatGraphTime,
  stripPreviewMarkdown,
  type CollapsedSegmentInfo,
  type ConversationDagAnalysis,
  type ConversationGraphNodeData,
  type EndpointGraphNodeData,
  type MessageGraphNodeData,
} from "./graphModel";

export interface GraphInspectorProps {
  session: AuthSession;
  dag: ConversationDagAnalysis;
  selectedData: ConversationGraphNodeData | null;
  selectedSegment: CollapsedSegmentInfo | null;
  busyAction: boolean;
  actionError: string | null;
  onClose: () => void;
  onSwitchBranch: (branchId: string) => void;
  onFocusNode: (nodeId: string) => void;
  onExpandSegment: (segmentId: string) => void;
  onForkFromNode?: (branchId: string, nodeId: string) => Promise<void> | void;
  onRenameBranch?: (branch: BranchItem) => Promise<void> | void;
  onToggleArchiveBranch?: (branch: BranchItem) => Promise<void> | void;
}

function FullMessageLoader({
  session,
  branchId,
  nodeId,
  fallbackText,
}: {
  session: AuthSession;
  branchId: string;
  nodeId: string;
  fallbackText: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const { data, isFetching, isError } = useQuery({
    queryKey: ["messages", branchId],
    queryFn: () => fetchMessages(session, branchId),
    enabled: expanded,
    staleTime: 30_000,
  });

  const fullMessage = data?.find((m) => m.node_id === nodeId);

  if (!expanded) {
    return (
      <div className="space-y-2">
        <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-foreground/90 [overflow-wrap:anywhere]">
          {fallbackText}
        </p>
        <button
          type="button"
          onClick={() => setExpanded(true)}
          className="inline-flex cursor-pointer items-center gap-1 text-[11.5px] font-medium text-violet-600 transition-colors hover:text-violet-500 dark:text-violet-400 dark:hover:text-violet-300"
        >
          <FileText className="size-3" />
          加载完整原文
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {isFetching && !fullMessage ? (
        <div className="flex items-center gap-1.5 py-2 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin" />
          正在读取完整消息…
        </div>
      ) : isError ? (
        <p className="text-xs text-muted-foreground">暂时无法加载完整正文，以下为节点摘要：{fallbackText}</p>
      ) : (
        <div className="dap-subtle-scroll max-h-56 overflow-y-auto rounded-xl border border-border/60 bg-muted/35 p-2.5 text-[12.5px] leading-relaxed whitespace-pre-wrap text-foreground/90 [overflow-wrap:anywhere]">
          {fullMessage?.content || fallbackText}
        </div>
      )}
      <button
        type="button"
        onClick={() => setExpanded(false)}
        className="cursor-pointer text-[11.5px] text-muted-foreground transition-colors hover:text-foreground"
      >
        收起全文
      </button>
    </div>
  );
}

export function GraphInspector({
  session,
  dag,
  selectedData,
  selectedSegment,
  busyAction,
  actionError,
  onClose,
  onSwitchBranch,
  onFocusNode,
  onExpandSegment,
  onForkFromNode,
  onRenameBranch,
  onToggleArchiveBranch,
}: GraphInspectorProps) {
  if (!selectedData) return null;

  const footer =
    selectedData.kind === "endpoint" ? (
      <EndpointInspectorFooter
        dag={dag}
        data={selectedData}
        busyAction={busyAction}
        onSwitchBranch={onSwitchBranch}
        onRenameBranch={onRenameBranch}
        onToggleArchiveBranch={onToggleArchiveBranch}
      />
    ) : selectedData.kind === "segment" && selectedSegment ? (
      <Button
        type="button"
        className="w-full rounded-xl"
        onClick={() => onExpandSegment(selectedSegment.id)}
      >
        展开这 {selectedSegment.count} 条消息
      </Button>
    ) : selectedData.kind === "message" ? (
      <MessageInspectorFooter
        dag={dag}
        data={selectedData}
        busyAction={busyAction}
        onSwitchBranch={onSwitchBranch}
        onForkFromNode={onForkFromNode}
      />
    ) : null;

  return (
    <aside
      data-testid="conversation-graph-inspector"
      aria-label="节点详情预览"
      className="flex max-h-[46dvh] w-full shrink-0 flex-col border-t border-border/75 bg-card/95 text-card-foreground backdrop-blur-md md:max-h-none md:w-[332px] md:border-t-0 md:border-l"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/65 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          {selectedData.kind === "endpoint" ? (
            <GitBranch className="size-4 shrink-0 text-violet-500 dark:text-violet-400" />
          ) : selectedData.kind === "segment" ? (
            <Layers className="size-4 shrink-0 text-muted-foreground" />
          ) : selectedData.isForkPoint ? (
            <GitFork className="size-4 shrink-0 text-violet-500 dark:text-violet-400" />
          ) : selectedData.isReferenceNode ? (
            <Link2 className="size-4 shrink-0 text-indigo-500 dark:text-indigo-400" />
          ) : (
            <FileText className="size-4 shrink-0 text-muted-foreground" />
          )}
          <h3 className="truncate text-sm font-medium text-foreground">
            {selectedData.kind === "endpoint"
              ? selectedData.branchName
              : selectedData.kind === "segment"
                ? `折叠区间（${selectedData.count} 条消息）`
                : selectedData.roleLabel}
          </h3>
        </div>
        <button
          type="button"
          aria-label="关闭详情面板"
          onClick={onClose}
          className="cursor-pointer rounded-lg p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      <div className="dap-subtle-scroll min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3.5 text-sm">
        {selectedData.kind === "message" && (
          <MessageInspectorBody
            key={selectedData.nodeId}
            session={session}
            dag={dag}
            data={selectedData}
            onFocusNode={onFocusNode}
          />
        )}

        {selectedData.kind === "endpoint" && (
          <EndpointInspectorBody
            dag={dag}
            data={selectedData}
            onFocusNode={onFocusNode}
          />
        )}

        {selectedData.kind === "segment" && selectedSegment && (
          <div className="space-y-3.5">
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              <span className="rounded-full bg-muted px-2 py-0.5 text-foreground/85">
                共 {selectedSegment.count} 条消息
              </span>
              {selectedSegment.userCount > 0 && <span>你 {selectedSegment.userCount} 条</span>}
              {selectedSegment.assistantCount > 0 && <span>· Agent {selectedSegment.assistantCount} 条</span>}
              {selectedSegment.firstTime && (
                <span className="inline-flex items-center gap-1">
                  · <Clock className="size-3" />
                  {selectedSegment.firstTime}
                  {selectedSegment.lastTime && selectedSegment.lastTime !== selectedSegment.firstTime
                    ? ` – ${selectedSegment.lastTime}`
                    : ""}
                </span>
              )}
            </div>

            <div className="space-y-2 rounded-xl border border-border/65 bg-muted/30 p-3 text-xs">
              <div>
                <div className="text-[11px] text-muted-foreground">区间首条</div>
                <p className="mt-0.5 line-clamp-2 text-foreground/90">{selectedSegment.firstPreview || "空消息"}</p>
              </div>
              {selectedSegment.count > 1 && (
                <div className="border-t border-border/50 pt-2">
                  <div className="text-[11px] text-muted-foreground">区间末条</div>
                  <p className="mt-0.5 line-clamp-2 text-foreground/90">{selectedSegment.lastPreview || "空消息"}</p>
                </div>
              )}
            </div>

            <p className="text-[11.5px] leading-relaxed text-muted-foreground">
              折叠仅用于简化长会话视图，不会改变真实消息图谱结构。
            </p>
          </div>
        )}

        {actionError && (
          <p role="alert" className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {actionError}
          </p>
        )}
      </div>

      {footer && (
        <div className="shrink-0 border-t border-border/65 bg-card/95 px-4 py-3">
          {footer}
        </div>
      )}
    </aside>
  );
}

function MessageInspectorBody({
  session,
  dag,
  data,
  onFocusNode,
}: {
  session: AuthSession;
  dag: ConversationDagAnalysis;
  data: MessageGraphNodeData;
  onFocusNode: (nodeId: string) => void;
}) {
  const outRefs = dag.outgoingReferences.get(data.nodeId) ?? [];
  const inRefs = dag.incomingReferences.get(data.nodeId) ?? [];
  const forkedBranches = dag.forkPoints.get(data.nodeId) ?? [];
  const passingBranches = data.passingBranchIds
    .map((id) => dag.branchById.get(id))
    .filter((b): b is BranchItem => Boolean(b));

  const fullTextBranchId = passingBranches[0]?.branch_id ?? data.branch;

  return (
    <div className="space-y-4">
      {/* Meta strip */}
      <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
        <span className="rounded-full bg-muted px-2 py-0.5 font-medium text-foreground/85">
          {data.roleLabel}
        </span>
        {data.timeLabel && (
          <span className="inline-flex items-center gap-1 text-muted-foreground tabular-nums">
            <Clock className="size-3" />
            {data.timeLabel}
          </span>
        )}
        {data.isActivePath && (
          <span className="rounded-full bg-violet-500/12 px-2 py-0.5 font-medium text-violet-700 dark:bg-violet-400/15 dark:text-violet-300">
            位于当前路径
          </span>
        )}
        {data.isForkPoint && (
          <span className="rounded-full bg-violet-500/10 px-2 py-0.5 text-violet-700 dark:bg-violet-400/15 dark:text-violet-300">
            分叉点
          </span>
        )}
      </div>

      {/* Summary + on-demand full message */}
      <div className="rounded-xl border border-border/65 bg-muted/25 p-3">
        <FullMessageLoader
          session={session}
          branchId={fullTextBranchId}
          nodeId={data.nodeId}
          fallbackText={data.preview}
        />
      </div>

      {/* Derived branches at this fork point */}
      {forkedBranches.length > 0 && (
        <section className="space-y-1.5">
          <div className="text-[11.5px] font-medium text-muted-foreground">
            从此分叉派生（{forkedBranches.length}）
          </div>
          <div className="space-y-1">
            {forkedBranches.map((br) => (
              <div
                key={br.branch_id}
                className="flex items-center justify-between gap-2 rounded-xl border border-border/60 bg-background/60 px-2.5 py-2"
              >
                <div className="flex min-w-0 items-center gap-1.5">
                  <GitBranch className="size-3.5 shrink-0 text-violet-500/80 dark:text-violet-400" />
                  <span className="truncate text-xs font-medium text-foreground">
                    {branchDisplayName(br)}
                  </span>
                  {br.archived && (
                    <span className="shrink-0 text-[10px] text-muted-foreground">已归档</span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => onFocusNode(endpointNodeId(br.branch_id))}
                  className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <Crosshair className="size-3" />
                  定位终点
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Outgoing cross-branch references */}
      {outRefs.length > 0 && (
        <section className="space-y-2">
          <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-indigo-600 dark:text-indigo-300">
            <Link2 className="size-3.5" />
            跨分支引用（{outRefs.length}）
          </div>
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            仅引用来源分支当时的已提交结论，保留当前工作区文件，不执行工作区合并。
          </p>
          <div className="space-y-1.5">
            {outRefs.map((ref) => {
              const srcBranch = dag.branchById.get(ref.sourceBranchId);
              const srcMsg = dag.messageById.get(ref.sourceNodeId);
              return (
                <div
                  key={`${ref.sourceBranchId}:${ref.sourceNodeId}`}
                  className="rounded-xl border border-indigo-500/25 bg-indigo-500/[0.05] p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-foreground">
                      {branchDisplayName(srcBranch)}
                    </span>
                    <button
                      type="button"
                      onClick={() => onFocusNode(ref.sourceNodeId)}
                      className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-indigo-600 hover:bg-indigo-500/10 dark:text-indigo-300"
                    >
                      <Crosshair className="size-3" />
                      定位来源
                    </button>
                  </div>
                  {srcMsg && (
                    <p className="mt-1 line-clamp-2 text-[11.5px] text-muted-foreground">
                      {stripPreviewMarkdown(srcMsg.preview)}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Incoming cross-branch references */}
      {inRefs.length > 0 && (
        <section className="space-y-1.5">
          <div className="text-[11.5px] font-medium text-muted-foreground">
            被其他分支引用（{inRefs.length}）
          </div>
          <div className="space-y-1">
            {inRefs.map((ref) => {
              const targetBranch = dag.branchById.get(ref.targetBranchId);
              return (
                <div
                  key={`${ref.targetNodeId}:${ref.sourceNodeId}`}
                  className="flex items-center justify-between gap-2 rounded-xl border border-border/60 px-2.5 py-1.5 text-xs"
                >
                  <span className="truncate text-foreground/85">
                    {branchDisplayName(targetBranch)}
                  </span>
                  <button
                    type="button"
                    onClick={() => onFocusNode(ref.targetNodeId)}
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <Crosshair className="size-3" />
                    查看引用处
                  </button>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}

function MessageInspectorFooter({
  dag,
  data,
  busyAction,
  onSwitchBranch,
  onForkFromNode,
}: {
  dag: ConversationDagAnalysis;
  data: MessageGraphNodeData;
  busyAction: boolean;
  onSwitchBranch: (branchId: string) => void;
  onForkFromNode?: (branchId: string, nodeId: string) => Promise<void> | void;
}) {
  const passingBranches = data.passingBranchIds
    .map((id) => dag.branchById.get(id))
    .filter((b): b is BranchItem => Boolean(b));
  const switchCandidates = passingBranches.filter((b) => b.branch_id !== dag.currentBranchId);
  const forkSourceBranch =
    passingBranches.find((b) => b.branch_id === dag.currentBranchId && !b.archived) ??
    passingBranches.find((b) => !b.archived) ??
    null;
  const canFork =
    Boolean(onForkFromNode) &&
    Boolean(forkSourceBranch) &&
    (data.role === "user" || data.role === "assistant");

  return (
    <div className="space-y-2">
      <div className="text-[11px] font-medium text-muted-foreground">
        {passingBranches.length > 1 ? "途经此节点的分支" : "所属分支"}
      </div>

      {switchCandidates.length === 1 && passingBranches.length === 1 ? (
        <Button
          type="button"
          data-testid="graph-explicit-switch-btn"
          className="w-full justify-between rounded-xl"
          disabled={busyAction}
          onClick={() => onSwitchBranch(switchCandidates[0].branch_id)}
        >
          <span className="truncate">切换到「{branchDisplayName(switchCandidates[0])}」</span>
          <ArrowRight className="size-4 shrink-0" />
        </Button>
      ) : (
        <div className="dap-subtle-scroll max-h-28 space-y-1.5 overflow-y-auto">
          {passingBranches.map((br) => {
            const isCurrent = br.branch_id === dag.currentBranchId;
            return (
              <div
                key={br.branch_id}
                className={cn(
                  "flex items-center justify-between gap-2 rounded-xl border px-2.5 py-1.5 text-xs",
                  isCurrent
                    ? "border-violet-500/40 bg-violet-500/[0.08]"
                    : "border-border/65 bg-background/60",
                )}
              >
                <span className="flex min-w-0 items-center gap-1.5 font-medium text-foreground">
                  <GitBranch className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate">{branchDisplayName(br)}</span>
                </span>
                {isCurrent ? (
                  <span className="shrink-0 text-[11px] font-medium text-violet-600 dark:text-violet-300">
                    当前分支
                  </span>
                ) : (
                  <button
                    type="button"
                    data-testid={`graph-explicit-switch-${br.branch_id}`}
                    disabled={busyAction}
                    onClick={() => onSwitchBranch(br.branch_id)}
                    className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg bg-foreground px-2.5 py-1 text-[11px] font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
                  >
                    切换
                    <ArrowRight className="size-3" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}

      {canFork && forkSourceBranch && (
        <Button
          type="button"
          variant="outline"
          data-testid="graph-fork-from-node-btn"
          disabled={busyAction}
          className="w-full gap-1.5 rounded-xl text-xs"
          onClick={() => void onForkFromNode?.(forkSourceBranch.branch_id, data.nodeId)}
        >
          {busyAction ? <Loader2 className="size-3.5 animate-spin" /> : <GitFork className="size-3.5" />}
          从此历史节点派生新分支
        </Button>
      )}
    </div>
  );
}

function EndpointInspectorBody({
  dag,
  data,
  onFocusNode,
}: {
  dag: ConversationDagAnalysis;
  data: EndpointGraphNodeData;
  onFocusNode: (nodeId: string) => void;
}) {
  const parentBranch = data.parentBranchId ? dag.branchById.get(data.parentBranchId) : null;
  const headMsg = data.headNodeId ? dag.messageById.get(data.headNodeId) : null;

  return (
    <div className="space-y-3.5">
      {/* Lifecycle vs Runtime status rows kept explicitly separate */}
      <div className="space-y-2 rounded-xl border border-border/65 bg-muted/25 p-3 text-xs">
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">分支状态</span>
          <span className="font-medium text-foreground">
            {data.isDefault ? "主干" : data.archived ? "已归档" : "活跃"}
            {data.isCurrent ? " · 当前所在" : ""}
          </span>
        </div>
        {(data.isRunning || data.isWaiting) && (
          <div className="flex items-center justify-between gap-2 border-t border-border/50 pt-2">
            <span className="text-muted-foreground">任务状态</span>
            <span
              className={cn(
                "font-medium",
                data.isWaiting
                  ? "text-amber-600 dark:text-amber-400"
                  : "text-sky-600 dark:text-sky-400",
              )}
            >
              {data.isWaiting ? "等待处理" : "运行中"}
            </span>
          </div>
        )}
        <div className="flex items-center justify-between gap-2 border-t border-border/50 pt-2">
          <span className="text-muted-foreground">累计消息</span>
          <span className="tabular-nums text-foreground">
            {data.totalMessages} 条{data.ownMessages !== data.totalMessages ? `（本分支新增 ${data.ownMessages} 条）` : ""}
          </span>
        </div>
      </div>

      {/* Fork lineage origin */}
      {parentBranch && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-border/60 px-3 py-2 text-xs">
          <div className="min-w-0">
            <div className="text-[11px] text-muted-foreground">派生来源</div>
            <div className="truncate font-medium text-foreground">{branchDisplayName(parentBranch)}</div>
          </div>
          {data.forkFromNodeId && (
            <button
              type="button"
              onClick={() => onFocusNode(data.forkFromNodeId!)}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-violet-600 transition-colors hover:bg-violet-500/10 dark:text-violet-300"
            >
              <Crosshair className="size-3" />
              定位分叉点
            </button>
          )}
        </div>
      )}

      {/* Authoritative head node summary */}
      <div className="space-y-1.5 rounded-xl border border-border/65 bg-muted/25 p-3">
        <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
          <span>分支最新消息</span>
          {headMsg?.created_at && <span className="tabular-nums">{formatGraphTime(headMsg.created_at)}</span>}
        </div>
        <p className="line-clamp-4 text-[12.5px] leading-relaxed text-foreground/90 [overflow-wrap:anywhere]">
          {data.latestPreview}
        </p>
      </div>
    </div>
  );
}

function EndpointInspectorFooter({
  dag,
  data,
  busyAction,
  onSwitchBranch,
  onRenameBranch,
  onToggleArchiveBranch,
}: {
  dag: ConversationDagAnalysis;
  data: EndpointGraphNodeData;
  busyAction: boolean;
  onSwitchBranch: (branchId: string) => void;
  onRenameBranch?: (branch: BranchItem) => Promise<void> | void;
  onToggleArchiveBranch?: (branch: BranchItem) => Promise<void> | void;
}) {
  const branch = dag.branchById.get(data.branch);

  return (
    <div className="space-y-2">
      {data.isCurrent ? (
        <div className="rounded-xl border border-violet-500/35 bg-violet-500/[0.08] px-3 py-2 text-center text-xs font-medium text-violet-700 dark:text-violet-300">
          当前正在此分支
        </div>
      ) : (
        <Button
          type="button"
          data-testid="graph-explicit-switch-btn"
          disabled={busyAction}
          className="w-full justify-between rounded-xl"
          onClick={() => onSwitchBranch(data.branch)}
        >
          <span>切换到此分支</span>
          <ArrowRight className="size-4" />
        </Button>
      )}

      {branch && !branch.is_default && (onRenameBranch || onToggleArchiveBranch) && (
        <div className="grid grid-cols-2 gap-2">
          {onRenameBranch && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busyAction}
              className="gap-1.5 rounded-xl text-xs"
              onClick={() => void onRenameBranch(branch)}
            >
              <Pencil className="size-3.5" />
              重命名
            </Button>
          )}
          {onToggleArchiveBranch && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busyAction}
              className="gap-1.5 rounded-xl text-xs"
              onClick={() => void onToggleArchiveBranch(branch)}
            >
              {branch.archived ? (
                <>
                  <ArchiveRestore className="size-3.5" />
                  恢复分支
                </>
              ) : (
                <>
                  <Archive className="size-3.5" />
                  归档分支
                </>
              )}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
