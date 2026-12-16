"use client";

import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  KeyRound,
  ListChecks,
  Plug,
  ShieldAlert,
  X,
} from "lucide-react";
import React from "react";

import type { AttentionItem, AttentionType } from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";
import {
  type AttentionTreeGroupNode,
  buildAttentionTree,
  resolveItemSeverity,
} from "./attentionTree";

function typeLabelAndIcon(item: AttentionItem): { label: string; icon: React.ReactNode } {
  const effectiveType: AttentionType =
    item.type ||
    (item.kind === "approval"
      ? "human_approval"
      : item.kind === "connector_auth"
        ? "connector_auth"
        : item.kind === "run_failed"
          ? "execution_failed"
          : "human_input");

  switch (effectiveType) {
    case "human_approval":
      return { label: "等待确认", icon: <ShieldAlert className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" /> };
    case "human_choice":
      return { label: "等待选择", icon: <ListChecks className="size-3.5 shrink-0 text-sky-600 dark:text-sky-400" /> };
    case "secure_input":
      return { label: "安全输入", icon: <KeyRound className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" /> };
    case "connector_auth":
      return { label: "连接失效", icon: <Plug className="size-3.5 shrink-0 text-rose-600 dark:text-rose-400" /> };
    case "execution_failed":
      return { label: "执行失败", icon: <AlertCircle className="size-3.5 shrink-0 text-rose-600 dark:text-rose-400" /> };
    case "human_input":
    default:
      return { label: "等待输入", icon: <AlertCircle className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" /> };
  }
}

function AttentionLeafItem({
  item,
  onSelect,
  onDismiss,
}: {
  item: AttentionItem;
  onSelect: (item: AttentionItem) => void;
  onDismiss: (itemId: string) => void;
}) {
  const { label, icon } = typeLabelAndIcon(item);
  const title =
    item.title?.trim() ||
    item.session_title?.trim() ||
    item.workflow_name?.trim() ||
    item.conversation_title?.trim() ||
    item.summary;
  const reason = item.description?.trim() || item.summary;
  const waitLabel = formatRelativeActivity(item.created_at || item.updated_at);
  const severity = resolveItemSeverity(item);

  return (
    <div
      data-testid={`attention-leaf-${item.id || item.item_id}`}
      className="group relative flex items-start gap-2 rounded-xl px-2.5 py-2 transition-colors hover:bg-muted/70"
    >
      <button
        type="button"
        onClick={() => onSelect(item)}
        className="flex min-w-0 flex-1 cursor-pointer items-start gap-2 text-left"
      >
        <span className="mt-0.5">{icon}</span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center justify-between gap-2">
            <span className="truncate text-[12.5px] font-medium text-foreground">{title}</span>
            {waitLabel && (
              <span className="shrink-0 text-[10.5px] tabular-nums text-muted-foreground/80">
                {waitLabel}
              </span>
            )}
          </span>
          <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <span
              className={`shrink-0 font-medium ${
                severity === "critical"
                  ? "text-rose-600 dark:text-rose-400"
                  : severity === "high"
                    ? "text-amber-600 dark:text-amber-400"
                    : "text-foreground/75"
              }`}
            >
              {label}
            </span>
            {reason && reason !== title && (
              <>
                <span aria-hidden="true" className="text-muted-foreground/45">·</span>
                <span className="truncate">{reason}</span>
              </>
            )}
          </span>
        </span>
      </button>

      {item.dismissible && (
        <button
          type="button"
          aria-label="忽略提示"
          title="忽略已确认的失败提示"
          onClick={(e) => {
            e.stopPropagation();
            onDismiss(item.id || item.item_id);
          }}
          className="mt-0.5 shrink-0 cursor-pointer rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-background hover:text-foreground group-hover:opacity-100 focus-visible:opacity-100"
        >
          <X className="size-3" />
        </button>
      )}
    </div>
  );
}

function AttentionTreeNode({
  node,
  depth,
  collapsedNodeIds,
  onToggleCollapse,
  onSelect,
  onDismiss,
}: {
  node: AttentionTreeGroupNode;
  depth: number;
  collapsedNodeIds: Record<string, boolean>;
  onToggleCollapse: (nodeId: string) => void;
  onSelect: (item: AttentionItem) => void;
  onDismiss: (itemId: string) => void;
}) {
  const collapsed = Boolean(collapsedNodeIds[node.id]);

  return (
    <div
      data-testid={`attention-tree-node-${node.id}`}
      className={depth > 0 ? "ml-3 border-l border-border/60 pl-2" : "space-y-0.5"}
    >
      <button
        type="button"
        aria-expanded={!collapsed}
        onClick={() => onToggleCollapse(node.id)}
        className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1 text-left transition-colors hover:bg-muted/50"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          {collapsed ? (
            <ChevronRight className="size-3 shrink-0 text-muted-foreground" />
          ) : (
            <ChevronDown className="size-3 shrink-0 text-muted-foreground" />
          )}
          <span className="truncate text-[11.5px] font-medium text-foreground/85" title={node.label}>
            {node.label}
          </span>
        </span>
        <span className="shrink-0 rounded-full bg-foreground/[0.07] px-1.5 py-0.25 text-[10px] font-medium tabular-nums text-muted-foreground">
          {node.count}
        </span>
      </button>

      {!collapsed && (
        <div className="space-y-0.5 pt-0.5">
          {node.children.map((child) => (
            <AttentionTreeNode
              key={child.id}
              node={child}
              depth={depth + 1}
              collapsedNodeIds={collapsedNodeIds}
              onToggleCollapse={onToggleCollapse}
              onSelect={onSelect}
              onDismiss={onDismiss}
            />
          ))}
          {node.items.map((item) => (
            <AttentionLeafItem
              key={item.dedup_key || item.id || item.item_id}
              item={item}
              onSelect={onSelect}
              onDismiss={onDismiss}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function AttentionTab({
  items,
  collapsedNodeIds,
  onToggleCollapse,
  onSelect,
  onDismiss,
}: {
  items: readonly AttentionItem[];
  collapsedNodeIds: Record<string, boolean>;
  onToggleCollapse: (nodeId: string) => void;
  onSelect: (item: AttentionItem) => void;
  onDismiss: (itemId: string) => void;
}) {
  const tree = React.useMemo(() => buildAttentionTree(items), [items]);

  if (tree.length === 0) {
    return (
      <div
        data-testid="attention-empty-state"
        className="flex flex-col items-center justify-center gap-2 py-10 text-center"
      >
        <CheckCircle2 className="size-6 text-emerald-600/80 dark:text-emerald-400/80" />
        <p className="text-xs font-medium text-foreground">暂无待处理阻塞</p>
        <p className="text-[11px] text-muted-foreground">需要人工介入的审批、输入或异常会汇聚在这里</p>
      </div>
    );
  }

  return (
    <div data-testid="attention-tree-list" className="space-y-2.5">
      {tree.map((root) => (
        <AttentionTreeNode
          key={root.id}
          node={root}
          depth={0}
          collapsedNodeIds={collapsedNodeIds}
          onToggleCollapse={onToggleCollapse}
          onSelect={onSelect}
          onDismiss={onDismiss}
        />
      ))}
    </div>
  );
}
