"use client";

import { AtSign, Copy, Loader2, Play, Trash2, X } from "lucide-react";
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { HttpEntryKind, WorkflowNodeSpec, WorkflowNodeType } from "@/lib/api";
import { nodeSpecIcon } from "./WorkflowCard";
import { nodeDisplayLabel, nodeLabels } from "./workflowGraph";
import { nodeIconTokenFor } from "./nodes/workflowNodeTokens";

export interface ReferencedWorkflowNode {
  id: string;
  type: WorkflowNodeType;
  title: string;
  httpEntryKind?: HttpEntryKind;
}

const VALID_NODE_TYPES = new Set<WorkflowNodeType>([
  "input",
  "file_parse",
  "llm",
  "tool",
  "http_request",
  "knowledge",
  "code",
  "condition",
  "merge",
  "human_review",
  "subworkflow",
  "timer",
  "for_each",
  "resource_lease",
  "output",
]);

const NODE_REF_LINE_RE = /^\[引用节点:\s*([a-zA-Z0-9_-]+)\s*\|\s*([a-z_]+)\s*\|\s*([^\]]+)\]\s*$/;

export function toReferencedWorkflowNode(spec: WorkflowNodeSpec): ReferencedWorkflowNode {
  return {
    id: spec.id,
    type: spec.type,
    title: spec.title?.trim() || nodeDisplayLabel(spec),
    httpEntryKind: spec.http_entry_kind,
  };
}

export function encodeWorkflowNodeRefs(nodes: ReferencedWorkflowNode[]): string {
  if (nodes.length === 0) return "";
  return (
    nodes
      .map((node) => {
        const safeTitle = (node.title || nodeLabels[node.type] || node.id)
          .replace(/[\r\n\]]+/g, " ")
          .trim();
        return `[引用节点: ${node.id} | ${node.type} | ${safeTitle}]`;
      })
      .join("\n") + "\n"
  );
}

export function parseWorkflowNodeRefs(raw: string): {
  refs: ReferencedWorkflowNode[];
  body: string;
} {
  const lines = raw.split("\n");
  const refs: ReferencedWorkflowNode[] = [];
  let cursor = 0;
  while (cursor < lines.length) {
    const line = lines[cursor].trim();
    if (!line) {
      if (refs.length > 0) {
        cursor += 1;
        continue;
      }
      break;
    }
    const match = NODE_REF_LINE_RE.exec(line);
    if (!match) break;
    const [, id, rawType, title] = match;
    const type = VALID_NODE_TYPES.has(rawType as WorkflowNodeType)
      ? (rawType as WorkflowNodeType)
      : "llm";
    refs.push({ id, type, title: title.trim() });
    cursor += 1;
  }
  return {
    refs,
    body: lines.slice(cursor).join("\n").trim(),
  };
}

export function WorkflowNodeRefChip({
  node,
  onRemove,
  onSelect,
  compact = false,
}: {
  node: ReferencedWorkflowNode;
  onRemove?: () => void;
  onSelect?: (nodeId: string) => void;
  compact?: boolean;
}) {
  const Icon = nodeSpecIcon(node.type, node.httpEntryKind);
  const tone = nodeIconTokenFor(node.type, node.httpEntryKind);
  const label = node.title || nodeLabels[node.type] || node.id;

  return (
    <span
      data-testid={`workflow-node-ref-chip-${node.id}`}
      title={`${label} (${node.id})`}
      className={`inline-flex max-w-[230px] items-center gap-1.5 rounded-lg border border-border/80 bg-background/90 text-foreground shadow-2xs transition-colors dark:bg-neutral-900/90 ${
        compact ? "px-1.5 py-0.5 text-[11px]" : "px-2 py-1 text-[11.5px]"
      }`}
    >
      <span
        className={`flex shrink-0 items-center justify-center rounded-md ${tone} ${
          compact ? "size-4" : "size-4.5"
        }`}
      >
        <Icon className={compact ? "size-2.5" : "size-3"} />
      </span>
      {onSelect ? (
        <button
          type="button"
          onClick={() => onSelect(node.id)}
          className="min-w-0 truncate font-medium text-foreground hover:underline"
        >
          {label}
        </button>
      ) : (
        <span className="min-w-0 truncate font-medium text-foreground">{label}</span>
      )}
      <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
        {nodeLabels[node.type]}
      </span>
      {onRemove && (
        <button
          type="button"
          data-testid={`workflow-node-ref-remove-${node.id}`}
          aria-label={`移除引用 ${label}`}
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          className="ml-0.5 inline-flex size-4 shrink-0 cursor-pointer items-center justify-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-3" />
        </button>
      )}
    </span>
  );
}

export interface WorkflowNodeContextMenuState {
  nodeId: string;
  x: number;
  y: number;
}

export function WorkflowNodeContextMenu({
  spec,
  x,
  y,
  readOnly,
  canDelete,
  runningSingleNode,
  canRunSingleNode,
  runDisabledReason,
  onRunSingle,
  onReference,
  onDuplicate,
  onDelete,
  onClose,
}: {
  spec: WorkflowNodeSpec;
  x: number;
  y: number;
  readOnly: boolean;
  canDelete: boolean;
  runningSingleNode: boolean;
  canRunSingleNode: boolean;
  runDisabledReason?: string;
  onRunSingle: () => void;
  onReference: () => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number }>({ left: x, top: y });

  useLayoutEffect(() => {
    const el = menuRef.current;
    const width = el?.offsetWidth || 192;
    const height = el?.offsetHeight || 208;
    const edge = 12;
    const left = Math.max(edge, Math.min(x, window.innerWidth - width - edge));
    const top = Math.max(edge, Math.min(y, window.innerHeight - height - edge));
    setPos({ left, top });
  }, [x, y]);

  useEffect(() => {
    const handlePointerDown = (event: MouseEvent) => {
      if (menuRef.current?.contains(event.target as Node)) return;
      onClose();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    const handleWindowChange = () => onClose();
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", handleWindowChange);
    window.addEventListener("blur", handleWindowChange);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", handleWindowChange);
      window.removeEventListener("blur", handleWindowChange);
    };
  }, [onClose]);

  if (typeof document === "undefined") return null;

  const Icon = nodeSpecIcon(spec.type, spec.http_entry_kind);
  const tone = nodeIconTokenFor(spec.type, spec.http_entry_kind);
  const title = spec.title?.trim() || nodeDisplayLabel(spec);
  const duplicateDisabled = readOnly || spec.type === "input";
  const deleteDisabled = readOnly || !canDelete;

  return createPortal(
    <div
      ref={menuRef}
      role="menu"
      aria-label={`节点 ${title} 操作菜单`}
      data-testid="workflow-node-context-menu"
      data-base-ui-portal=""
      onContextMenu={(e) => e.preventDefault()}
      style={{
        position: "fixed",
        left: pos.left,
        top: pos.top,
        zIndex: 150,
      }}
      className="w-48 rounded-xl border border-border/90 bg-popover p-1.5 text-xs text-popover-foreground shadow-lg ring-1 ring-black/[0.04] dark:ring-white/[0.06]"
    >
      {/* Compact node identity header */}
      <div className="mb-1 flex items-center gap-2 border-b border-border/60 px-2 pt-1 pb-1.5">
        <span className={`flex size-5 shrink-0 items-center justify-center rounded-md ${tone}`}>
          <Icon className="size-3" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[11.5px] font-medium text-foreground">{title}</div>
          <div className="truncate font-mono text-[10px] text-muted-foreground">{spec.id}</div>
        </div>
      </div>

      {/* 1. 单独运行 */}
      <button
        type="button"
        role="menuitem"
        data-testid="node-ctx-run"
        disabled={!canRunSingleNode || runningSingleNode}
        title={runDisabledReason}
        onClick={onRunSingle}
        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-45"
      >
        {runningSingleNode ? (
          <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" />
        ) : (
          <Play className="size-3.5 shrink-0 text-muted-foreground" />
        )}
        <span className="flex-1">{runningSingleNode ? "运行中…" : "单独运行"}</span>
      </button>

      {/* 2. 引用 */}
      <button
        type="button"
        role="menuitem"
        data-testid="node-ctx-reference"
        disabled={readOnly}
        title={readOnly ? "当前为只读模式，不可引用修改" : undefined}
        onClick={onReference}
        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-45"
      >
        <AtSign className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="flex-1">引用</span>
      </button>

      {/* 3. 复制 */}
      <button
        type="button"
        role="menuitem"
        data-testid="node-ctx-duplicate"
        disabled={duplicateDisabled}
        title={
          spec.type === "input"
            ? "输入节点不可复制"
            : readOnly
              ? "当前为只读模式"
              : undefined
        }
        onClick={onDuplicate}
        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-45"
      >
        <Copy className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="flex-1">复制</span>
      </button>

      <div className="my-1 h-px bg-border/65" />

      {/* 4. 删除（红色背景，二次确认） */}
      <button
        type="button"
        role="menuitem"
        data-testid="node-ctx-delete"
        disabled={deleteDisabled}
        title={
          !canDelete
            ? "输入节点为工作流起点，不可删除"
            : readOnly
              ? "当前为只读模式"
              : "删除节点（需二次确认）"
        }
        onClick={onDelete}
        className="flex w-full cursor-pointer items-center gap-2 rounded-lg bg-red-600 px-2 py-1.5 text-left text-xs font-medium text-white transition-colors hover:bg-red-700 disabled:cursor-not-allowed disabled:bg-red-600/35 disabled:text-white/75 dark:bg-red-600/90 dark:hover:bg-red-500"
      >
        <Trash2 className="size-3.5 shrink-0" />
        <span className="flex-1">删除</span>
      </button>
    </div>,
    document.body,
  );
}
