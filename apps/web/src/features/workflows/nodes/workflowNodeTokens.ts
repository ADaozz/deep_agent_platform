import type { HttpEntryKind, WorkflowNodeRunItem, WorkflowNodeType } from "@/lib/api";
import { isWaitingWorkflowRunStatus } from "../workflowRunStatus";

/**
 * Unified visual specification for every workflow canvas node.
 * Design benchmark: Linear / Raycast / n8n — crisp hairlines, low-saturation type icons,
 * strict orthogonality between node type and runtime state, calm at 20–50 node scale.
 */
export const WORKFLOW_NODE_TOKENS = {
  widthPx: 256,
  widthClass: "w-[256px]",
  radiusClass: "rounded-xl",
  paddingXClass: "px-3",
  headerPaddingClass: "px-3 py-2.5",
  overviewHeaderPaddingClass: "px-3 py-3",
  iconBoxClass: "size-6 rounded-md",
  overviewIconBoxClass: "size-7 rounded-lg",
  iconSizeClass: "size-3.5",
  overviewIconSizeClass: "size-4",
  titleClass: "text-[12.5px] font-medium leading-tight tracking-[-0.01em] text-foreground",
  overviewTitleClass: "text-[14px] font-medium leading-snug tracking-[-0.01em] text-foreground",
  rowTextClass: "text-[11px] leading-snug",
  metaTextClass: "text-[10px] leading-tight text-muted-foreground",
  dividerClass: "border-t border-border/60",
  subtleSurfaceClass: "bg-[var(--wf-node-surface-subtle)]",
  /** Exact vertical centers of Header zone for left target & default right source handles. */
  headerHandleTopDetailClass: "!top-[22px]",
  headerHandleTopOverviewClass: "!top-[26px]",
  portSizeDetailClass: "!size-2",
  portSizeOverviewClass: "!size-2.5",
} as const;

/**
 * Low-saturation icon tokens — type color is strictly confined to the icon glyph
 * and its subtle tinted box, never bleeding onto card borders, top strips, or backgrounds.
 */
export const NODE_TYPE_ICON_TOKENS: Record<WorkflowNodeType, string> = {
  input: "bg-sky-500/10 text-sky-600 dark:bg-sky-400/12 dark:text-sky-400",
  file_parse: "bg-orange-500/10 text-orange-600 dark:bg-orange-400/12 dark:text-orange-400",
  llm: "bg-indigo-500/10 text-indigo-600 dark:bg-indigo-400/12 dark:text-indigo-400",
  code: "bg-cyan-500/10 text-cyan-700 dark:bg-cyan-400/12 dark:text-cyan-400",
  knowledge: "bg-emerald-500/10 text-emerald-600 dark:bg-emerald-400/12 dark:text-emerald-400",
  tool: "bg-blue-500/10 text-blue-600 dark:bg-blue-400/12 dark:text-blue-400",
  http_request: "bg-muted text-muted-foreground",
  condition: "bg-violet-500/10 text-violet-600 dark:bg-violet-400/12 dark:text-violet-400",
  merge: "bg-purple-500/10 text-purple-600 dark:bg-purple-400/12 dark:text-purple-400",
  human_review: "bg-amber-500/12 text-amber-600 dark:bg-amber-400/12 dark:text-amber-400",
  subworkflow: "bg-rose-500/10 text-rose-600 dark:bg-rose-400/12 dark:text-rose-400",
  timer: "bg-sky-500/10 text-sky-600 dark:bg-sky-400/12 dark:text-sky-400",
  for_each: "bg-indigo-500/10 text-indigo-600 dark:bg-indigo-400/12 dark:text-indigo-400",
  resource_lease: "bg-emerald-500/10 text-emerald-600 dark:bg-emerald-400/12 dark:text-emerald-400",
  output: "bg-teal-500/10 text-teal-600 dark:bg-teal-400/12 dark:text-teal-400",
};

export function nodeIconTokenFor(type: WorkflowNodeType, httpEntryKind?: HttpEntryKind | null): string {
  if (type === "http_request" && httpEntryKind === "web_collect") {
    return "bg-muted text-muted-foreground";
  }
  return NODE_TYPE_ICON_TOKENS[type];
}

/** Calm muted neutral/slate palette for MiniMap so 20–50 node maps stay legible without rainbow clutter. */
export const NODE_MINIMAP_COLORS: Record<WorkflowNodeType, string> = {
  input: "#64748b",
  file_parse: "#64748b",
  llm: "#71717a",
  code: "#64748b",
  knowledge: "#64748b",
  tool: "#64748b",
  http_request: "#52525b",
  condition: "#78716c",
  merge: "#64748b",
  human_review: "#b45309",
  subworkflow: "#64748b",
  timer: "#0284c7",
  for_each: "#4f46e5",
  resource_lease: "#059669",
  output: "#0f766e",
};

export type NodeVisualState =
  | "default"
  | "selected"
  | "running"
  | "waiting"
  | "completed"
  | "failed"
  | "unconfigured"
  | "skipped"
  | "cancelled";

export interface NodeRuntimeChrome {
  state: NodeVisualState;
  /** Crisp single-layer border + focus outline (zero outer glow, zero gradients, zero top accent stripe). */
  containerClass: string;
  /** Static status dot color for NodeStatusFooter (zero pulse/breathing). */
  statusDotClass: string;
  /** Opacity modifier for skipped/cancelled/dimmed nodes. */
  opacityClass: string;
}

export function resolveNodeRuntimeChrome(opts: {
  status?: WorkflowNodeRunItem["status"];
  selected?: boolean;
  highlighted?: boolean;
  dimmed?: boolean;
  hasConfigErrors?: boolean;
  isDisconnected?: boolean;
  isOverview?: boolean;
}): NodeRuntimeChrome {
  const { status, selected, highlighted, dimmed, hasConfigErrors, isDisconnected, isOverview } = opts;
  const isWaiting = isWaitingWorkflowRunStatus(status);

  const opacityClass = dimmed
    ? "opacity-35"
    : status === "SKIPPED"
      ? "opacity-55"
      : status === "CANCELLED" || status === "CANCELLING"
        ? "opacity-60"
        : "";

  const statusDotClass =
    status === "COMPLETED"
      ? "bg-emerald-500"
      : status === "RUNNING"
        ? "bg-sky-500"
        : isWaiting
          ? "bg-amber-500"
          : status === "FAILED"
            ? "bg-destructive"
            : status === "CANCELLED" || status === "CANCELLING"
              ? "bg-muted-foreground/60"
              : "bg-muted-foreground/45";

  if (status === "RUNNING") {
    return {
      state: "running",
      containerClass: selected
        ? "border-sky-500 shadow-[0_0_0_1px_rgba(14,165,233,0.45)]"
        : "border-sky-500/75",
      statusDotClass,
      opacityClass,
    };
  }

  if (status === "FAILED") {
    return {
      state: "failed",
      containerClass: selected
        ? "border-destructive shadow-[0_0_0_1px_color-mix(in_srgb,var(--destructive)_45%,transparent)]"
        : "border-destructive/70",
      statusDotClass,
      opacityClass,
    };
  }

  if (isWaiting) {
    return {
      state: "waiting",
      containerClass: selected
        ? "border-amber-500 shadow-[0_0_0_1px_rgba(245,158,11,0.40)]"
        : "border-amber-500/65",
      statusDotClass,
      opacityClass,
    };
  }

  if (selected) {
    return {
      state: "selected",
      containerClass:
        "border-[var(--wf-node-border-selected)] shadow-[0_0_0_1px_var(--wf-node-border-selected)]",
      statusDotClass,
      opacityClass,
    };
  }

  if (highlighted) {
    return {
      state: status === "COMPLETED" ? "completed" : "default",
      containerClass: "border-[var(--wf-node-border-selected)]",
      statusDotClass,
      opacityClass,
    };
  }

  if (status === "COMPLETED") {
    return {
      state: "completed",
      containerClass: "border-emerald-500/35 hover:border-emerald-500/55",
      statusDotClass,
      opacityClass,
    };
  }

  if (status === "SKIPPED") {
    return {
      state: "skipped",
      containerClass: "border-dashed border-[var(--wf-node-border)]",
      statusDotClass,
      opacityClass,
    };
  }

  if (status === "CANCELLED" || status === "CANCELLING") {
    return {
      state: "cancelled",
      containerClass: "border-[var(--wf-node-border)]",
      statusDotClass,
      opacityClass,
    };
  }

  if (hasConfigErrors || isDisconnected) {
    return {
      state: "unconfigured",
      containerClass: isDisconnected
        ? "border-dashed border-amber-500/65 hover:border-amber-500/85"
        : "border-dashed border-destructive/55 hover:border-destructive/75",
      statusDotClass,
      opacityClass,
    };
  }

  return {
    state: "default",
    containerClass: isOverview
      ? "border-[var(--wf-node-border-overview)] hover:border-[var(--wf-node-border-hover)]"
      : "border-[var(--wf-node-border)] hover:border-[var(--wf-node-border-hover)]",
    statusDotClass,
    opacityClass,
  };
}
