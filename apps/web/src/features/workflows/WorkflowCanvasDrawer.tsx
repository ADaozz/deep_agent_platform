"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEdge,
  BaseEdge,
  ConnectionLineType,
  Controls,
  EdgeLabelRenderer,
  getBezierPath,
  ReactFlow,
  type Connection,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeChange,
  type NodePositionChange,
  type ReactFlowInstance,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK from "elkjs/lib/elk.bundled.js";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Clock,
  FlaskConical,
  History,
  Layers,
  LayoutGrid,
  Loader2,
  Maximize2,
  Minimize2,
  Pause,
  Play,
  Plus,
  Redo2,
  Repeat,
  Map as MapIcon,
  ShieldCheck,
  Trash2,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { createPortal } from "react-dom";
import { useModalHost } from "@/components/modal/ModalHost";
import { alignDrag, AlignmentGuides, type Guide } from "./WorkflowAlignment";
import { WorkflowCanvasBackground } from "./WorkflowCanvasBackground";
import { FitWorkflow, WorkflowOverview, type ViewportControlMode } from "./WorkflowViewport";
import { useWorkflowAutosave } from "./useWorkflowAutosave";
import { collectInputs } from "./WorkflowInputs";
import { WorkflowHighlightContext, WorkflowNodeCard, type FlowNodeData } from "./WorkflowNodeCard";
import { WorkflowNodeInspector, type WorkflowInspectorSectionTab } from "./WorkflowNodeInspector";
import { buildWorkflowValidationSummary } from "./workflowValidation";
import {
  addStep,
  availableTypes,
  branchLabelFor,
  branchLabels,
  branchOf,
  canConnect,
  computeHoverHighlight,
  conditionBranchesOf,
  connectSteps,
  fallbackPosition,
  nodeDescriptions,
  nodeLabels,
  removeEdge,
  variablesFor,
  type Branch,
  type NewNodeType,
  type StepLocation,
  type WorkflowHoverFocus,
} from "./workflowGraph";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  fetchModels,
  knowledgeApi,
  type WorkflowDSL,
  type WorkflowEdgeKind,
  type WorkflowNodeRunItem,
  type WorkflowNodeSpec,
  type WorkflowNodeType,
  type WorkflowStateFieldSpec,
  workflowsApi,
} from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { nodeTypeIcon, workflowStatusMeta } from "./WorkflowCard";

const NODE_MINIMAP_COLORS: Record<WorkflowNodeType, string> = {
  input: "#0ea5e9",
  file_parse: "#f97316",
  llm: "#6366f1",
  code: "#0891b2",
  knowledge: "#10b981",
  tool: "#3b82f6",
  condition: "#8b5cf6",
  parallel: "#06b6d4",
  merge: "#a855f7",
  human_review: "#f59e0b",
  output: "#14b8a6",
};

interface FlowEdgeData extends Record<string, unknown> {
  edgeIndex: number;
  branch?: Branch;
  branchLabel?: string;
  edgeKind?: WorkflowEdgeKind;
  maxIterations?: number;
  flowState?: "idle" | "running" | "waiting" | "completed" | "failed" | "skipped" | "loop_back";
  highlighted?: boolean;
  dimmed?: boolean;
  readOnly?: boolean;
  onInsert?: (edgeIndex: number) => void;
  onRemove?: (edgeIndex: number) => void;
}

function WorkflowDataEdge(props: EdgeProps<Edge<FlowEdgeData>>) {
  const edgeData = props.data;
  const highlightSet = useContext(WorkflowHighlightContext);
  const isLoopBack = edgeData?.edgeKind === "loop_back";
  const [bezierPath, bezierX, bezierY] = getBezierPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    sourcePosition: props.sourcePosition,
    targetX: props.targetX,
    targetY: props.targetY,
    targetPosition: props.targetPosition,
    curvature: 0.35,
  });

  // Render bounded loop_back edges as a clean arching curve below the nodes so it never collides with forward edges.
  const arcDepth = Math.max(96, Math.abs(props.sourceX - props.targetX) * 0.28);
  const controlY = Math.max(props.sourceY, props.targetY) + arcDepth;
  const edgePath = isLoopBack
    ? `M ${props.sourceX} ${props.sourceY} C ${props.sourceX + 40} ${controlY}, ${props.targetX - 40} ${controlY}, ${props.targetX} ${props.targetY}`
    : bezierPath;
  const labelX = isLoopBack ? (props.sourceX + props.targetX) / 2 : bezierX;
  const labelY = isLoopBack ? controlY - 22 : bezierY;

  const edgeHighlighted = Boolean(
    highlightSet && edgeData && highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const edgeDimmed = Boolean(
    highlightSet && edgeData && !highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const isHighlighted = Boolean(edgeHighlighted || props.selected);
  const flowState = edgeData?.flowState ?? (isLoopBack ? "loop_back" : "idle");
  const edgeStyle = {
    ...props.style,
    ...(isHighlighted ? { stroke: "#6366f1", strokeWidth: 2.25 } : {}),
    ...(edgeDimmed ? { opacity: 0.2 } : {}),
  };
  const showFlowOverlay = !edgeDimmed && flowState !== "skipped";
  const flowStroke = isHighlighted
    ? "#818cf8"
    : isLoopBack
      ? "#a78bfa"
      : flowState === "running"
        ? "#818cf8"
        : flowState === "completed"
          ? "#34d399"
          : flowState === "waiting"
            ? "#fbbf24"
            : flowState === "failed"
              ? "#f87171"
              : "var(--wf-edge-flow-idle)";
  const flowSpeedClass =
    flowState === "running" || isHighlighted
      ? "wf-edge-flow-fast"
      : flowState === "completed" || flowState === "waiting" || isLoopBack
        ? "wf-edge-flow-medium"
        : "wf-edge-flow-calm";
  // Condition CASE labels already live inside the aligned CASE rows on the card;
  // only show explicit edge pill for loop_back or when selected/hovered.
  const displayLabel = isLoopBack
    ? `循环 · 最多 ${edgeData?.maxIterations ?? 3} 次`
    : edgeData?.branchLabel
      ? edgeData.branchLabel
      : edgeData?.branch
        ? (branchLabels[edgeData.branch] ?? edgeData.branch)
        : props.label
          ? String(props.label)
          : null;

  return (
    <>
      <BaseEdge
        id={props.id}
        path={edgePath}
        style={edgeStyle}
        markerEnd={props.markerEnd}
        interactionWidth={22}
      />
      {showFlowOverlay && (
        <path
          d={edgePath}
          fill="none"
          data-testid={`wf-edge-flow-${edgeData?.edgeIndex ?? props.id}`}
          className={`wf-edge-flow-overlay ${flowSpeedClass}`}
          style={{
            stroke: flowStroke,
            strokeWidth: isHighlighted || flowState === "running" ? 2.5 : 2,
            pointerEvents: "none",
          }}
        />
      )}
      <EdgeLabelRenderer>
        <div
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "all",
          }}
          className={`nodrag nopan group/edge -m-2 flex items-center gap-1 p-2 transition-opacity ${
            edgeDimmed ? "opacity-25" : "opacity-100"
          }`}
        >
          {displayLabel && (isLoopBack || isHighlighted) && (
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium shadow-2xs ${
                isLoopBack
                  ? "border-violet-500/40 bg-violet-50 text-violet-700 dark:bg-violet-950/90 dark:text-violet-300"
                  : isHighlighted
                    ? "border-indigo-500/40 bg-background/95 text-indigo-600 dark:text-indigo-300"
                    : "border-border bg-background/95 text-muted-foreground"
              }`}
            >
              {isLoopBack && <Repeat className="size-2.5" />}
              {displayLabel}
            </span>
          )}
          {!edgeData?.readOnly && edgeData && (
            <div
              className={`flex items-center gap-0.5 transition-opacity ${
                props.selected ? "opacity-100" : "opacity-0 group-hover/edge:opacity-100"
              }`}
            >
              {!isLoopBack && (
                <button
                  type="button"
                  title="在此连线上插入节点"
                  aria-label={`在连线 ${edgeData.edgeIndex + 1} 上插入节点`}
                  onClick={(e) => {
                    e.stopPropagation();
                    edgeData.onInsert?.(edgeData.edgeIndex);
                  }}
                  className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs hover:border-indigo-500 hover:bg-indigo-500 hover:text-white"
                >
                  <Plus className="size-3" />
                </button>
              )}
              <button
                type="button"
                title="断开此连线"
                aria-label={`断开连线 ${edgeData.edgeIndex + 1}`}
                onClick={(e) => {
                  e.stopPropagation();
                  edgeData.onRemove?.(edgeData.edgeIndex);
                }}
                className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs hover:border-destructive hover:bg-destructive hover:text-white"
              >
                <X className="size-3" />
              </button>
            </div>
          )}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { workflowNode: WorkflowNodeCard };
const edgeTypes = { workflowEdge: WorkflowDataEdge };

function estimateNodeHeight(dsl: WorkflowDSL, spec: WorkflowNodeSpec): number {
  if (spec.type === "condition") {
    return 56 + conditionBranchesOf(spec).length * 46;
  }
  if (spec.type === "input") {
    const count = Math.min(4, Object.keys(dsl.inputs ?? {}).length);
    return 62 + Math.max(1, count) * 28;
  }
  if (spec.type === "llm" || spec.type === "knowledge" || spec.type === "output" || spec.type === "code") {
    return 144;
  }
  return 116;
}

async function runElkLayout(
  dsl: WorkflowDSL,
  measured?: Map<string, { width: number; height: number }>,
): Promise<Map<string, { x: number; y: number }>> {
  const elk = new ELK();
  const forwardEdges = dsl.edges
    .map((e, i) => ({ e, i }))
    .filter(({ e }) => e.edge_kind !== "loop_back");
  const graph = await elk.layout({
    id: "workflow-root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.spacing.nodeNode": "44",
      "elk.layered.spacing.nodeNodeBetweenLayers": "76",
    },
    children: dsl.nodes.map((n) => {
      const m = measured?.get(n.id);
      return {
        id: n.id,
        width: m?.width || 264,
        height: m?.height || estimateNodeHeight(dsl, n),
      };
    }),
    edges: forwardEdges.map(({ e, i }) => ({ id: `e_${i}`, sources: [e.source], targets: [e.target] })),
  });
  const map = new Map<string, { x: number; y: number }>();
  for (const child of graph.children ?? []) {
    map.set(child.id, { x: Math.round(child.x ?? 0), y: Math.round(child.y ?? 0) });
  }
  return map;
}

export function WorkflowCanvasDrawer({
  session,
  workflowId,
  initialRunId = null,
  embedded = false,
  focusMode = false,
  statusHost,
  actionHost,
  leftOverlayInset = 0,
  topLeftInset = 0,
  onPendingChange,
  agentBusy = false,
  onClose,
  onWorkflowChanged,
}: {
  session: AuthSession;
  workflowId: string;
  initialRunId?: string | null;
  embedded?: boolean;
  /** Whether the workspace is currently in canvas focus mode (floating AI panel). */
  focusMode?: boolean;
  statusHost?: HTMLElement | null;
  actionHost?: HTMLElement | null;
  /** Horizontal pixel inset occupied by an expanded left floating panel over the canvas. */
  leftOverlayInset?: number;
  /** Horizontal pixel offset for top-left canvas controls so they clear both expanded panel and collapsed toggle. */
  topLeftInset?: number;
  onPendingChange?: (pending: boolean) => void;
  agentBusy?: boolean;
  onClose?: () => void;
  onWorkflowChanged?: () => void;
}) {
  const { theme } = useTheme();
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const canvasContainerRef = useRef<HTMLDivElement | null>(null);
  const rightInspectorRef = useRef<HTMLElement | null>(null);
  const reactFlowRef = useRef<ReactFlowInstance<Node<FlowNodeData>, Edge<FlowEdgeData>> | null>(null);
  const [hoverFocus, setHoverFocus] = useState<WorkflowHoverFocus | null>(null);
  const [viewportMode, setViewportMode] = useState<ViewportControlMode>("fit");
  const [focusSeq, setFocusSeq] = useState(0);
  const [rightOverlayInset, setRightOverlayInset] = useState(0);

  const [dsl, setDsl] = useState<WorkflowDSL | null>(null);
  const [undoStack, setUndoStack] = useState<WorkflowDSL[]>([]);
  const [redoStack, setRedoStack] = useState<WorkflowDSL[]>([]);
  const [dirty, setDirty] = useState(false);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"inspector" | "state" | "runs" | "versions" | "schedules" | null>(
    initialRunId ? "runs" : null,
  );
  const [inspectorSectionReq, setInspectorSectionReq] = useState<{
    tab: WorkflowInspectorSectionTab;
    seq: number;
  } | null>(null);
  const [newStateKey, setNewStateKey] = useState("");
  const [newStateType, setNewStateType] = useState<NonNullable<WorkflowStateFieldSpec["type"]>>("string");
  const [newStateReducer, setNewStateReducer] = useState<NonNullable<WorkflowStateFieldSpec["reducer"]>>("replace");
  const [newStateDesc, setNewStateDesc] = useState("");
  const [activeRunId, setActiveRunId] = useState<string | null>(initialRunId);
  const [busy, setBusy] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  useEffect(() => {
    if (!statusMessage) return;
    const timer = setTimeout(() => setStatusMessage(null), 6000);
    return () => clearTimeout(timer);
  }, [statusMessage]);
  const [reviewComment, setReviewComment] = useState("");
  const [stepPicker, setStepPicker] = useState<StepLocation | null>(null);
  const stepPickerFromHoverRef = useRef(false);
  const pickerHoverCloseRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearPickerHoverTimer = useCallback(() => {
    if (pickerHoverCloseRef.current) {
      clearTimeout(pickerHoverCloseRef.current);
      pickerHoverCloseRef.current = null;
    }
  }, []);
  useEffect(() => () => clearPickerHoverTimer(), [clearPickerHoverTimer]);
  const [mapOverride, setMapOverride] = useState<boolean | null>(null);
  const [layoutRevision, setLayoutRevision] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    if (!isFullscreen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsFullscreen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isFullscreen]);

  // Schedule creation form state
  const [schedName, setSchedName] = useState("");
  const [schedPreset, setSchedPreset] = useState<"daily" | "weekly" | "custom">("weekly");
  const [schedCron, setSchedCron] = useState("0 17 * * 5");
  const [schedTz, setSchedTz] = useState("Asia/Shanghai");

  const [rfNodes, setRfNodes, onRfNodesChange] = useNodesState<Node<FlowNodeData>>([]);
  const [rfEdges, setRfEdges, onRfEdgesChange] = useEdgesState<Edge<FlowEdgeData>>([]);
  const latestDsl = useRef(dsl);
  React.useLayoutEffect(() => {
    latestDsl.current = dsl;
  }, [dsl]);
  const layoutSeededRef = useRef<string | null>(null);

  const { data: workflow, isLoading } = useQuery({
    queryKey: ["workflow", session.tenantId, workflowId],
    queryFn: () => workflowsApi(session).get(workflowId),
    staleTime: 5_000,
  });

  const { data: runs = [], refetch: refetchRuns } = useQuery({
    queryKey: ["workflow-runs", session.tenantId, workflowId],
    queryFn: () => workflowsApi(session).listRuns(workflowId, 20),
    refetchInterval: 4000,
  });

  const resolvedRunId = activeRunId ?? runs[0]?.workflow_run_id ?? null;

  const { data: runDetail, refetch: refetchRunDetail } = useQuery({
    queryKey: ["workflow-run-detail", session.tenantId, resolvedRunId],
    queryFn: () => workflowsApi(session).getRun(resolvedRunId!),
    enabled: Boolean(resolvedRunId),
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === "RUNNING" || st === "PENDING" || st === "READY" ? 2000 : false;
    },
  });

  const { data: schedules = [], refetch: refetchSchedules } = useQuery({
    queryKey: ["workflow-schedules", session.tenantId, workflowId],
    queryFn: () => workflowsApi(session).listSchedules(workflowId),
  });

  const hasLlmNodes = Boolean(dsl?.nodes.some((n) => n.type === "llm"));
  const hasKnowledgeNodes = Boolean(dsl?.nodes.some((n) => n.type === "knowledge"));

  const { data: catalogModels } = useQuery({
    queryKey: ["workflow-inspector-models", session.tenantId],
    queryFn: () => fetchModels(session).catch(() => []),
    enabled: hasLlmNodes,
    staleTime: 60_000,
    retry: false,
  });

  const { data: catalogSpaces } = useQuery({
    queryKey: ["workflow-inspector-spaces", session.tenantId],
    queryFn: () => knowledgeApi(session).spaces().catch(() => []),
    enabled: hasKnowledgeNodes,
    staleTime: 60_000,
    retry: false,
  });

  const modelNameMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const m of catalogModels ?? []) map[m.model_id] = m.label || m.model_id;
    return map;
  }, [catalogModels]);

  const spaceNameMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const s of catalogSpaces ?? []) map[s.space_id] = s.name;
    return map;
  }, [catalogSpaces]);

  const highlightSet = useMemo(
    () => (dsl ? computeHoverHighlight(dsl, hoverFocus) : null),
    [dsl, hoverFocus],
  );

  const handleFocusNode = useCallback((nodeId: string) => {
    setStepPicker(null);
    setHoverFocus(null);
    setSelectedNodeId(nodeId);
    setActiveTab("inspector");
    setViewportMode("focus");
    setFocusSeq((s) => s + 1);
  }, []);

  const handleUserViewportInteract = useCallback(() => {
    setViewportMode("manual");
  }, []);

  // Initialize or live-refresh local draft DSL from server (when user hasn't made unsaved manual edits)
  useEffect(() => {
    if (!workflow) return;
    const syncKey = `${workflow.workflow_id}:${workflow.updated_at}`;
    if (
      layoutSeededRef.current !== syncKey &&
      (!dirty || !layoutSeededRef.current?.startsWith(`${workflow.workflow_id}:`))
    ) {
      setDsl(workflow.draft_dsl);
      if (!layoutSeededRef.current?.startsWith(`${workflow.workflow_id}:`)) {
        setUndoStack([]);
        setRedoStack([]);
      }
      setDirty(false);
      layoutSeededRef.current = syncKey;
    }
  }, [workflow, dirty]);

  // Sync external initialRunId changes (e.g. clicking an Attention item)
  useEffect(() => {
    if (initialRunId) {
      setActiveRunId(initialRunId);
      setActiveTab("runs");
    }
  }, [initialRunId]);

  const commitDsl = useCallback(
    (next: WorkflowDSL) => {
      if (agentBusy || workflow?.archived) return;
      if (dsl) setUndoStack((u) => [...u.slice(-24), dsl]);
      setDsl(next);
      setRedoStack([]);
      setDirty(true);
    },
    [agentBusy, workflow?.archived, dsl],
  );

  const handleUndo = () => {
    if (!undoStack.length || !dsl) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((u) => u.slice(0, -1));
    setRedoStack((r) => [...r, dsl]);
    setDsl(prev);
    setDirty(true);
  };

  const handleRedo = () => {
    if (!redoStack.length || !dsl) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((r) => r.slice(0, -1));
    setUndoStack((u) => [...u, dsl]);
    setDsl(next);
    setDirty(true);
  };

  const handleDeleteNode = useCallback(
    (nodeId: string) => {
      if (!dsl) return;
      commitDsl({
        ...dsl,
        nodes: dsl.nodes.filter((n) => n.id !== nodeId),
        edges: dsl.edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
      });
      setSelectedNodeId((cur) => (cur === nodeId ? null : cur));
    },
    [commitDsl, dsl],
  );

  const nodeRunMap = useMemo(() => {
    const map = new Map<string, WorkflowNodeRunItem>();
    for (const nr of runDetail?.nodes ?? []) {
      map.set(nr.node_id, nr);
    }
    return map;
  }, [runDetail]);

  // Generate display coordinates only. Opening an unpositioned branch must not write a draft.
  const graphKey = JSON.stringify([dsl?.nodes.map((node) => node.id), dsl?.edges]);
  const [seed, setSeed] = useState<{ key: string; positions: Map<string, { x: number; y: number }> } | null>(null);
  useEffect(() => {
    if (!dsl || seed?.key === graphKey || dsl.nodes.some((node) => node.position)) return;
    if (new Set(dsl.edges.map((edge) => edge.source)).size === dsl.edges.length) return;
    let cancelled = false;
    void runElkLayout(dsl)
      .then((positions) => {
        if (!cancelled) setSeed({ key: graphKey, positions });
      })
      .catch(() => {
        /* Keep the linear fallback if layout is unavailable. */
      });
    return () => {
      cancelled = true;
    };
  }, [graphKey, dsl, seed]);

  const readOnly = agentBusy || !!workflow?.archived;

  const validationSummary = useMemo(
    () => buildWorkflowValidationSummary(dsl, workflow?.validation?.issues, dirty),
    [dsl, workflow?.validation?.issues, dirty],
  );
  const hasValidationErrors = validationSummary.errorCount > 0;

  const handleRemoveEdgeAt = useCallback(
    (edgeIndex: number) => {
      const current = latestDsl.current;
      if (!current) return;
      commitDsl(removeEdge(current, edgeIndex));
    },
    [commitDsl],
  );

  const handleQuickAdd = useCallback((location: StepLocation) => setStepPicker(location), []);

  // Build React Flow nodes & edges whenever DSL or run overlay updates.
  // Preserve existing React Flow node internals (measured, dragging) so updates NEVER flash/re-measure.
  useEffect(() => {
    if (!dsl) return;
    setRfNodes((prevNodes) => {
      const prevById = new Map(prevNodes.map((n) => [n.id, n]));
      return dsl.nodes.map((spec, idx) => {
        const prev = prevById.get(spec.id);
        const persisted =
          spec.position && typeof spec.position.x === "number" && typeof spec.position.y === "number"
            ? { x: spec.position.x, y: spec.position.y }
            : null;
        const position =
          (prev?.dragging ? prev.position : null) ??
          persisted ??
          (seed?.key === graphKey ? seed.positions.get(spec.id) : null) ??
          prev?.position ??
          fallbackPosition(idx);
        return {
          ...(prev ?? {}),
          id: spec.id,
          type: "workflowNode",
          selected: spec.id === selectedNodeId && activeTab === "inspector",
          deletable: false,
          position,
          data: {
            spec,
            dsl,
            nodeRun: nodeRunMap.get(spec.id),
            runStatus: runDetail?.status,
            runLabel: resolvedRunId ? `#${resolvedRunId.slice(-6)}` : undefined,
            issues: validationSummary.byNode.get(spec.id),
            readOnly,
            modelNameMap,
            spaceNameMap,
            onQuickAdd: handleQuickAdd,
            onFocusNode: handleFocusNode,
            onHoverFocus: setHoverFocus,
          },
        };
      });
    });

    const nodeById = new Map(dsl.nodes.map((n) => [n.id, n]));
    const defaultEdgeStroke = theme === "dark" ? "#64748b" : "#94a3b8";
    const nextEdges: Edge<FlowEdgeData>[] = dsl.edges.map((e, idx) => {
      const srcNode = nodeById.get(e.source);
      const srcStatus = nodeRunMap.get(e.source)?.status;
      const tgtStatus = nodeRunMap.get(e.target)?.status;
      const activeFlow = srcStatus === "COMPLETED" && tgtStatus === "RUNNING";
      const waitingFlow =
        srcStatus === "COMPLETED" && (tgtStatus === "WAITING_APPROVAL" || tgtStatus === "WAITING_INPUT");
      const failedFlow = srcStatus === "COMPLETED" && tgtStatus === "FAILED";
      const completedFlow = srcStatus === "COMPLETED" && tgtStatus === "COMPLETED";
      const isLoopBack = e.edge_kind === "loop_back";
      const flowState: FlowEdgeData["flowState"] = isLoopBack
        ? "loop_back"
        : activeFlow
          ? "running"
          : waitingFlow
            ? "waiting"
            : failedFlow
              ? "failed"
              : completedFlow
                ? "completed"
                : tgtStatus === "SKIPPED"
                  ? "skipped"
                  : "idle";
      const branch =
        srcNode?.type === "condition"
          ? (branchOf(e.condition_label) ?? conditionBranchesOf(srcNode)[0]?.id ?? "true")
          : undefined;
      const labelText = branch ? branchLabelFor(srcNode, branch) : (e.condition_label ?? undefined);
      return {
        id: e.id || `${e.source}->${e.target}#${idx}`,
        source: e.source,
        sourceHandle: branch,
        target: e.target,
        type: "workflowEdge",
        animated: false,
        label: labelText,
        data: {
          edgeIndex: idx,
          branch,
          branchLabel: labelText,
          edgeKind: e.edge_kind ?? "normal",
          maxIterations: e.max_iterations,
          flowState,
          readOnly,
          onInsert: (edgeIndex: number) => setStepPicker({ edgeIndex }),
          onRemove: handleRemoveEdgeAt,
        },
        style: {
          stroke: isLoopBack
            ? "#8b5cf6"
            : activeFlow
              ? "#6366f1"
              : waitingFlow
                ? "#f59e0b"
                : failedFlow
                  ? "#ef4444"
                  : completedFlow
                    ? "#10b981"
                    : tgtStatus === "SKIPPED"
                      ? "#a3a3a3"
                      : defaultEdgeStroke,
          strokeWidth: activeFlow ? 2.25 : waitingFlow || failedFlow ? 2 : completedFlow ? 1.9 : 1.75,
          strokeDasharray: isLoopBack ? "6 4" : tgtStatus === "SKIPPED" ? "4 4" : undefined,
        },
      };
    });

    setRfEdges(nextEdges);
  }, [
    dsl,
    seed,
    graphKey,
    selectedNodeId,
    activeTab,
    nodeRunMap,
    runDetail?.status,
    resolvedRunId,
    validationSummary,
    readOnly,
    modelNameMap,
    spaceNameMap,
    theme,
    handleQuickAdd,
    handleFocusNode,
    handleRemoveEdgeAt,
    setRfEdges,
    setRfNodes,
  ]);

  const handleAutoLayout = async () => {
    if (!dsl) return;
    const measured = new Map<string, { width: number; height: number }>();
    for (const n of reactFlowRef.current?.getNodes() ?? []) {
      if (n.measured?.width && n.measured?.height) {
        measured.set(n.id, { width: n.measured.width, height: n.measured.height });
      }
    }
    const positions = await runElkLayout(dsl, measured).catch(() => null);
    if (!positions) {
      setStatusMessage("自动布局失败，请重试");
      return;
    }
    if (latestDsl.current !== dsl) return;
    setViewportMode("fit");
    setLayoutRevision((v) => v + 1);
    commitDsl({
      ...dsl,
      nodes: dsl.nodes.map((n) => ({ ...n, position: positions.get(n.id) ?? n.position })),
    });
  };

  const resolveConnectionBranch = useCallback(
    (conn: { source?: string | null; sourceHandle?: string | null }): Branch | undefined => {
      if (!dsl || !conn.source) return undefined;
      const src = dsl.nodes.find((n) => n.id === conn.source);
      if (src?.type !== "condition") return undefined;
      if (conn.sourceHandle) return conn.sourceHandle;
      return conditionBranchesOf(src)[0]?.id ?? "true";
    },
    [dsl],
  );

  const handleIsValidConnection = useCallback(
    (conn: Connection | Edge) => {
      if (!dsl || !conn.source || !conn.target) return false;
      const branch = resolveConnectionBranch(conn);
      return canConnect(dsl, conn.source, conn.target, branch);
    },
    [dsl, resolveConnectionBranch],
  );

  const handleConnect = useCallback(
    (conn: Connection) => {
      if (!dsl || !conn.source || !conn.target) return;
      const branch = resolveConnectionBranch(conn);
      if (!canConnect(dsl, conn.source, conn.target, branch)) return;
      const next = connectSteps(dsl, conn.source, conn.target, branch);
      if (next === dsl) return;
      const edgeIndex = next.edges.length - 1;
      setRfEdges((eds) =>
        addEdge(
          {
            ...conn,
            id: `${conn.source}-${conn.target}-${branch ?? "default"}-${edgeIndex}`,
            sourceHandle: branch ?? null,
            type: "workflowEdge",
            data: {
              edgeIndex,
              branch,
              readOnly,
              onInsert: (idx: number) => setStepPicker({ edgeIndex: idx }),
              onRemove: handleRemoveEdgeAt,
            },
          },
          eds,
        ),
      );
      commitDsl(next);
    },
    [commitDsl, dsl, handleRemoveEdgeAt, readOnly, resolveConnectionBranch, setRfEdges],
  );

  const handleEdgesDelete = useCallback(
    (deletedEdges: Edge<FlowEdgeData>[]) => {
      if (!dsl || deletedEdges.length === 0) return;
      const indices = deletedEdges
        .map((e) => e.data?.edgeIndex)
        .filter((i): i is number => typeof i === "number")
        .sort((a, b) => b - a);
      if (!indices.length) return;
      let next = dsl;
      for (const index of indices) {
        next = removeEdge(next, index);
      }
      commitDsl(next);
    },
    [commitDsl, dsl],
  );

  const zoom = useRef(1);
  const [guides, setGuides] = useState<Guide[]>([]);
  const dragging = useRef(false);
  const handleNodesChange = (changes: NodeChange<Node<FlowNodeData>>[]) => {
    const moves = changes.filter(
      (change): change is NodePositionChange => change.type === "position" && !!change.position,
    );
    if (!dsl || !moves.length) return onRfNodesChange(changes);

    const active = moves.some((move) => move.dragging);
    const drag = active || dragging.current;
    dragging.current = active;
    const { positions, guides: nextGuides } = alignDrag(rfNodes, moves, drag ? zoom.current : null);
    const resolvedGuides = active ? nextGuides : [];
    setGuides((prev) => {
      if (prev.length === 0 && resolvedGuides.length === 0) return prev;
      if (
        prev.length === resolvedGuides.length &&
        prev.every((g, i) => g.axis === resolvedGuides[i].axis && g.coordinate === resolvedGuides[i].coordinate && g.snapped === resolvedGuides[i].snapped)
      ) {
        return prev;
      }
      return resolvedGuides;
    });
    onRfNodesChange(
      changes.map((change) =>
        change.type === "position" && positions.has(change.id)
          ? { ...change, position: positions.get(change.id) }
          : change,
      ),
    );
    if (active) return;
    const live = new Map(rfNodes.map((node) => [node.id, positions.get(node.id) ?? node.position]));
    commitDsl({
      ...dsl,
      nodes: dsl.nodes.map((spec) => {
        const point = live.get(spec.id);
        return point ? { ...spec, position: { x: Math.round(point.x), y: Math.round(point.y) } } : spec;
      }),
    });
  };

  const fitViewOptions = useMemo(
    () => ({
      padding: {
        top: "60px" as const,
        bottom: "54px" as const,
        left: `${Math.max(24, leftOverlayInset + 24)}px` as `${number}px`,
        right: "24px" as const,
      },
      maxZoom: 1.05,
    }),
    [leftOverlayInset],
  );

  const handleAddNode = (type: NewNodeType, location?: StepLocation) => {
    if (!dsl) return;
    const loc = location ?? stepPicker ?? (selectedNodeId ? { source: selectedNodeId } : {});
    setStepPicker(null);
    const id = `${type}_${Math.random().toString(36).slice(2, 6)}`;
    const next = addStep(dsl, { ...loc, type, id });
    if (next === dsl) return;
    commitDsl(next);
    setSelectedNodeId(id);
    setActiveTab("inspector");
  };

  const {
    saving,
    error: saveError,
    flush,
  } = useWorkflowAutosave(dirty ? dsl : null, async (snapshot) => {
    const key = ["workflow", session.tenantId, workflowId];
    const updated = await workflowsApi(session).updateDraft(workflowId, snapshot);
    await queryClient.cancelQueries({ queryKey: key });
    queryClient.setQueryData(key, { ...workflow, ...updated });
    if (latestDsl.current === snapshot) {
      setDirty(false);
      void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
      void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
    }
  });
  useEffect(() => {
    onPendingChange?.(dirty || saving);
  }, [dirty, saving, onPendingChange]);

  const handlePublish = async () => {
    setBusy("publish");
    setStatusMessage(null);
    try {
      const ver = await workflowsApi(session).publish(workflowId);
      setStatusMessage(`已发布版本 v${ver.version_num}`);
      void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
      void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
      onWorkflowChanged?.();
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "发布失败");
    } finally {
      setBusy(null);
    }
  };

  const handleStartRun = async (triggerType: "test" | "manual", versionId = workflow?.published_version_id) => {
    if (!dsl) return;
    const actionLabel = triggerType === "test" ? "试运行" : "正式运行";
    const runInputs = await collectInputs(modal, session, dsl, actionLabel);
    if (!runInputs) return;
    setBusy(triggerType);
    setStatusMessage(null);
    try {
      const run = await workflowsApi(session).startRun(workflowId, {
        trigger_type: triggerType,
        version_id: triggerType === "manual" ? versionId : null,
        inputs: runInputs,
      });
      setActiveRunId(run.workflow_run_id);
      if (triggerType === "manual" && !versionId) {
        void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
        onWorkflowChanged?.();
      }
      await refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "启动失败");
    } finally {
      setBusy(null);
    }
  };

  const handleRespondReview = async (nodeId: string, approved: boolean, action?: "approve" | "reject" | "skip") => {
    if (!resolvedRunId) return;
    setBusy("review");
    setStatusMessage(null);
    try {
      await workflowsApi(session).respondReview(resolvedRunId, nodeId, {
        approved,
        action: action ?? (approved ? "approve" : "reject"),
        comment: reviewComment.trim() || (action === "skip" ? "已跳过" : approved ? "确认通过" : "拒绝执行"),
      });
      setReviewComment("");
      setStatusMessage(action === "skip" ? "已跳过并继续执行" : approved ? "已批准继续执行" : "已拒绝并终止流程");
      await refetchRunDetail();
      await refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "提交失败");
    } finally {
      setBusy(null);
    }
  };

  const handleResumeFailed = async (retryNodeId?: string) => {
    if (!resolvedRunId) return;
    setBusy("resume");
    setStatusMessage(null);
    try {
      await workflowsApi(session).resumeRun(resolvedRunId, { retry_node_id: retryNodeId ?? null });
      setStatusMessage("已从中断节点恢复运行");
      await refetchRunDetail();
      await refetchRuns();
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "恢复失败");
    } finally {
      setBusy(null);
    }
  };

  const handleCreateSchedule = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy("schedule");
    setStatusMessage(null);
    try {
      if (!workflow?.published_version_id) {
        await workflowsApi(session).publish(workflowId);
      }
      const cron = schedPreset === "daily" ? "0 9 * * *" : schedPreset === "weekly" ? "0 17 * * 5" : schedCron.trim();
      await workflowsApi(session).createSchedule(workflowId, {
        name: schedName.trim() || `${workflow?.name ?? "工作流"}定时执行`,
        schedule_type: "cron",
        cron_expr: cron,
        timezone: schedTz,
      });
      setSchedName("");
      setStatusMessage("定时触发已创建");
      await refetchSchedules();
      void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "定时任务创建失败");
    } finally {
      setBusy(null);
    }
  };

  const selectedSpec = dsl?.nodes.find((n) => n.id === selectedNodeId) ?? null;
  const selectedRunNode = selectedNodeId ? (nodeRunMap.get(selectedNodeId) ?? null) : null;
  useEffect(() => {
    if (selectedNodeId && !selectedSpec) setSelectedNodeId(null);
  }, [selectedSpec, selectedNodeId]);
  const waitingNode = (runDetail?.nodes ?? []).find(
    (n) => n.status === "WAITING_APPROVAL" || n.status === "WAITING_INPUT",
  );

  const updateSelectedNode = (patch: Partial<WorkflowNodeSpec>) => {
    if (!dsl || !selectedNodeId) return;
    commitDsl({
      ...dsl,
      nodes: dsl.nodes.map((n) => (n.id === selectedNodeId ? { ...n, ...patch } : n)),
    });
  };

  const downloadFile = async (fileId: string) => {
    const res = await fetch(`/api/v1/files/${fileId}/content`, {
      headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fileId;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 15_000);
  };

  const activeExecution = runs.find((run) =>
    ["PENDING", "READY", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "CANCELLING"].includes(run.status),
  );
  const blocked = !!busy || !dsl || !!activeExecution || agentBusy || dirty || saving;
  const published = workflow?.versions?.find((version) => version.version_id === workflow.published_version_id);
  const unchanged = published && JSON.stringify(published.dsl) === JSON.stringify(workflow?.draft_dsl);
  const showMap =
    mapOverride ??
    (rfNodes.length >= 8 || (rfNodes.length >= 5 && new Set(rfEdges.map((edge) => edge.source)).size < rfEdges.length));
  const closeDetails = () => {
    setActiveTab(null);
    setSelectedNodeId(null);
    setStepPicker(null);
    setViewportMode((m) => (m === "focus" ? "manual" : m));
  };
  const detailPanelOpen = Boolean(activeTab && (activeTab !== "inspector" || selectedSpec));
  useEffect(() => {
    if (!detailPanelOpen) {
      setRightOverlayInset(0);
      return;
    }
    const measureOverlap = () => {
      const surface = canvasContainerRef.current;
      const panel = rightInspectorRef.current;
      if (!surface || !panel) {
        setRightOverlayInset(0);
        return;
      }
      const sr = surface.getBoundingClientRect();
      const pr = panel.getBoundingClientRect();
      const overlap = Math.max(0, Math.round(sr.right - pr.left));
      setRightOverlayInset((prev) => (Math.abs(prev - overlap) >= 2 ? overlap : prev));
    };
    measureOverlap();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measureOverlap);
    if (canvasContainerRef.current) ro.observe(canvasContainerRef.current);
    if (rightInspectorRef.current) ro.observe(rightInspectorRef.current);
    return () => ro.disconnect();
  }, [detailPanelOpen, activeTab]);
  const scopedVariables = useMemo(
    () => (dsl && selectedSpec ? variablesFor(dsl, selectedSpec.id) : []),
    [dsl, selectedSpec],
  );
  const incomingSources = useMemo(() => {
    if (!dsl || !selectedSpec) return [];
    const byId = new Map(dsl.nodes.map((n) => [n.id, n]));
    return dsl.edges
      .filter((e) => e.target === selectedSpec.id)
      .map((e) => byId.get(e.source))
      .filter((n): n is WorkflowNodeSpec => Boolean(n));
  }, [dsl, selectedSpec]);
  const stepPickerContextLabel = useMemo(() => {
    if (!stepPicker || !dsl) return null;
    if (stepPicker.edgeIndex !== undefined) {
      const edge = dsl.edges[stepPicker.edgeIndex];
      if (!edge) return "在连线上插入节点";
      const src = dsl.nodes.find((n) => n.id === edge.source);
      const tgt = dsl.nodes.find((n) => n.id === edge.target);
      const b = src?.type === "condition" ? branchOf(edge.condition_label) : undefined;
      return `插入到 ${src?.title || edge.source}${b ? ` (${branchLabels[b]})` : ""} → ${tgt?.title || edge.target}`;
    }
    if (stepPicker.source) {
      const src = dsl.nodes.find((n) => n.id === stepPicker.source);
      return `从「${src?.title || stepPicker.source}」${stepPicker.branch ? `（${branchLabels[stepPicker.branch]}）` : ""}添加下游节点`;
    }
    return null;
  }, [dsl, stepPicker]);
  const statusIndicators = (
    <>
      {saveError ? (
        <span role="alert">
          <button
            type="button"
            title={saveError}
            className="rounded-md bg-destructive/10 px-2 py-0.5 text-[11px] text-destructive"
            onClick={() => void flush()}
          >
            保存失败 · 重试
          </button>
        </span>
      ) : (
        <span role="status" className="shrink-0 whitespace-nowrap text-[11px] text-muted-foreground">
          {saving ? "保存中…" : dirty ? "待保存" : workflow && !workflow.archived ? "已保存" : ""}
        </span>
      )}
      {hasValidationErrors && (
        <button
          type="button"
          data-testid="workflow-validation-pill"
          title={
            validationSummary.firstErrorNodeId
              ? "点击定位到尚未完善配置的节点"
              : validationSummary.globalIssues.map((i) => i.message).join("；")
          }
          onClick={() => {
            if (validationSummary.firstErrorNodeId) {
              handleFocusNode(validationSummary.firstErrorNodeId);
            }
          }}
          className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-full bg-amber-500/12 px-2 py-0.5 text-[11px] font-medium text-amber-700 hover:bg-amber-500/20 dark:text-amber-300"
        >
          <AlertTriangle className="size-3 shrink-0" />
          {validationSummary.firstErrorNodeId
            ? `${validationSummary.errorCount} 项待完善`
            : validationSummary.globalIssues[0]?.message || `${validationSummary.errorCount} 处配置错误`}
        </button>
      )}
      {activeExecution && (
        <span className="shrink-0 whitespace-nowrap text-[11px] text-indigo-600 dark:text-indigo-400">
          {workflowStatusMeta(activeExecution.status).label}
        </span>
      )}
    </>
  );

  const actions = (
    <div
      className={
        embedded ? "contents" : "flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5"
      }
    >
      {!embedded ? (
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-sm font-semibold text-foreground">
              {dsl?.name || workflow?.name || "流程画布"}
            </h2>
            {workflow && (
              <span className="shrink-0 whitespace-nowrap rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                {workflow.published_version_id ? `已发布 v${workflow.latest_version_num}` : "草稿"}
              </span>
            )}
            {statusIndicators}
          </div>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-xs">
        {embedded && !statusHost ? statusIndicators : null}
        {statusMessage && <span className="max-w-48 break-words text-muted-foreground">{statusMessage}</span>}
        {!workflow?.archived && (
          <>
            <button
              type="button"
              title="使用当前草稿进行试运行，不影响已发布版本"
              disabled={blocked || hasValidationErrors}
              onClick={() => void handleStartRun("test")}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium enabled:hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            >
              <FlaskConical className="size-3.5 shrink-0" /> 试运行
            </button>
            <button
              type="button"
              title="将当前草稿固化为新的不可变发布版本"
              disabled={blocked || hasValidationErrors || unchanged}
              onClick={() => void handlePublish()}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-border px-2.5 py-1.5 text-xs enabled:hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Upload className="size-3.5 shrink-0" /> 发布
            </button>
            <button
              type="button"
              title={
                workflow?.published_version_id
                  ? `按已发布版本 v${workflow.latest_version_num} 正式运行`
                  : "发布当前草稿并正式运行"
              }
              disabled={blocked || (!workflow?.published_version_id && hasValidationErrors)}
              onClick={() => void handleStartRun("manual")}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg bg-neutral-900 px-2.5 py-1.5 text-xs font-medium text-white enabled:hover:bg-neutral-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900 dark:enabled:hover:bg-neutral-200"
            >
              <Play className="size-3.5 shrink-0" /> {workflow?.published_version_id ? "正式运行" : "发布并运行"}
            </button>
          </>
        )}
        {!embedded && (
          <button
            type="button"
            title={isFullscreen ? "退出全屏" : "全屏显示画布"}
            aria-label={isFullscreen ? "退出全屏" : "全屏显示画布"}
            data-testid="workflow-canvas-fullscreen-btn"
            onClick={() => setIsFullscreen((v) => !v)}
            className="shrink-0 cursor-pointer rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            {isFullscreen ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
          </button>
        )}
        {onClose && !embedded && !isFullscreen && (
          <button
            type="button"
            aria-label="关闭流程画布"
            onClick={onClose}
            className="shrink-0 rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        )}
      </div>
    </div>
  );
  return (
    <aside
      data-testid="workflow-canvas-drawer"
      data-fullscreen={isFullscreen ? "true" : "false"}
      aria-label="流程画布与调试"
      className={
        isFullscreen
          ? "fixed inset-3 z-50 flex flex-col overflow-hidden rounded-2xl border border-border bg-[var(--wf-canvas-bg)] shadow-2xl"
          : embedded
            ? "flex h-full min-h-0 min-w-0 flex-1 flex-col bg-transparent"
            : "flex h-full w-full shrink-0 flex-col border-l border-border bg-[var(--wf-canvas-bg)] lg:w-[min(54vw,660px)] xl:w-[min(52vw,760px)]"
      }
    >
      {embedded ? (
        <>
          {statusHost && createPortal(statusIndicators, statusHost)}
          {actionHost && createPortal(actions, actionHost)}
        </>
      ) : (
        actions
      )}

      {waitingNode && (
        <div
          data-testid="workflow-human-review-banner"
          data-wf-canvas-overlay="true"
          style={leftOverlayInset ? { paddingLeft: `${leftOverlayInset + 12}px` } : undefined}
          className="max-h-[40%] overflow-y-auto border-b border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs transition-[padding] duration-200 ease-out"
        >
          <div className="flex items-center gap-1.5 font-medium text-amber-800 dark:text-amber-300">
            <ShieldCheck className="size-4" />
            等待人工确认：{String(waitingNode.pending_interaction?.title || waitingNode.node_id)}
          </div>
          {Boolean(waitingNode.pending_interaction?.prompt) && (
            <p className="mt-1 text-foreground/90">{String(waitingNode.pending_interaction?.prompt)}</p>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={reviewComment}
              onChange={(e) => setReviewComment(e.target.value)}
              placeholder="补充意见（可选）"
              className="min-w-[160px] flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
            />
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void handleRespondReview(waitingNode.node_id, false, "reject")}
              className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs hover:bg-muted"
            >
              拒绝
            </button>
            {Boolean(waitingNode.pending_interaction?.allow_skip) && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void handleRespondReview(waitingNode.node_id, true, "skip")}
                className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs hover:bg-muted"
              >
                跳过
              </button>
            )}
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void handleRespondReview(waitingNode.node_id, true, "approve")}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700"
            >
              确认通过
            </button>
          </div>
        </div>
      )}

      <div className="@container relative flex min-h-0 flex-1 overflow-hidden">
        <div
          ref={canvasContainerRef}
          data-testid="workflow-canvas-surface"
          className="relative min-w-0 flex-1 overflow-hidden rounded-xl bg-[var(--wf-canvas-bg)]"
        >
          <div
            data-testid="workflow-canvas-toolbar"
            style={topLeftInset ? { left: `${topLeftInset}px` } : undefined}
            className="pointer-events-none absolute top-3 right-3 left-3 z-10 flex flex-wrap items-center justify-between gap-1.5 text-xs transition-[left] duration-200 ease-out"
          >
            <fieldset
              disabled={readOnly}
              data-wf-canvas-overlay="true"
              className="pointer-events-auto flex h-10 items-center gap-1 rounded-xl border border-border/70 bg-background/95 px-1.5 shadow-sm disabled:opacity-60"
            >
              <div
                className="relative"
                onMouseEnter={() => {
                  if (readOnly) return;
                  clearPickerHoverTimer();
                  setStepPicker((cur) => {
                    if (cur) return cur;
                    stepPickerFromHoverRef.current = true;
                    return selectedNodeId ? { source: selectedNodeId } : {};
                  });
                }}
                onMouseLeave={() => {
                  if (!stepPickerFromHoverRef.current) return;
                  clearPickerHoverTimer();
                  pickerHoverCloseRef.current = setTimeout(() => {
                    stepPickerFromHoverRef.current = false;
                    setStepPicker(null);
                  }, 120);
                }}
              >
                <button
                  type="button"
                  onClick={() => {
                    clearPickerHoverTimer();
                    stepPickerFromHoverRef.current = false;
                    setStepPicker((cur) => (cur ? null : selectedNodeId ? { source: selectedNodeId } : {}));
                  }}
                  className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-foreground hover:bg-muted"
                >
                  <Plus className="size-3.5 shrink-0" /> 添加节点
                </button>
                {stepPicker && dsl && (
                  <div className="absolute left-0 top-full z-20 pt-1">
                    <div
                      data-testid="workflow-step-picker"
                      className="grid max-h-[min(55vh,24rem)] w-56 grid-cols-1 gap-0.5 overflow-y-auto rounded-xl border border-border bg-background p-1 shadow-md"
                    >
                      {stepPickerContextLabel && (
                        <div className="flex items-center justify-between gap-1 border-b border-border/60 px-2 py-1.5 text-[11px] text-muted-foreground">
                          <span className="truncate" title={stepPickerContextLabel}>
                            {stepPickerContextLabel}
                          </span>
                          <button
                            type="button"
                            aria-label="关闭添加菜单"
                            onClick={() => {
                              stepPickerFromHoverRef.current = false;
                              setStepPicker(null);
                            }}
                            className="rounded p-0.5 hover:bg-muted hover:text-foreground"
                          >
                            <X className="size-3" />
                          </button>
                        </div>
                      )}
                      {availableTypes(
                        dsl,
                        Boolean(stepPicker.source || stepPicker.edgeIndex !== undefined),
                      ).map((t) => {
                        const Icon = nodeTypeIcon(t);
                        return (
                          <button
                            key={t}
                            type="button"
                            onClick={() => {
                              stepPickerFromHoverRef.current = false;
                              handleAddNode(t);
                            }}
                            className="flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-muted"
                          >
                            <Icon className="size-4 shrink-0 text-muted-foreground" />
                            <span className="min-w-0 flex-1">
                              <span className="block font-medium text-foreground">{nodeLabels[t]}</span>
                              <span className="block truncate text-[10px] text-muted-foreground">
                                {nodeDescriptions[t]}
                              </span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
              <button
                type="button"
                onClick={() => void handleAutoLayout()}
                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <LayoutGrid className="size-3.5 shrink-0" /> 自动布局
              </button>
              <button
                type="button"
                disabled={!undoStack.length}
                onClick={handleUndo}
                aria-label="撤销"
                className="shrink-0 rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35"
              >
                <Undo2 className="size-3.5" />
              </button>
              <button
                type="button"
                disabled={!redoStack.length}
                onClick={handleRedo}
                aria-label="重做"
                className="shrink-0 rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35"
              >
                <Redo2 className="size-3.5" />
              </button>
            </fieldset>
            <div
              data-wf-canvas-overlay="true"
              className="pointer-events-auto flex h-10 items-center gap-0.5 rounded-xl border border-border/70 bg-background/95 px-1.5 shadow-sm"
            >
              <button
                title="小地图"
                aria-label="小地图"
                aria-pressed={showMap}
                onClick={() => setMapOverride(!showMap)}
                className="rounded-lg p-1.5 hover:bg-muted aria-pressed:bg-muted"
              >
                <MapIcon className="size-3.5" />
              </button>
              {(
                [
                  ["state", "共享状态", Layers],
                  ["runs", "运行历史", History],
                  ["versions", "版本管理", Upload],
                  ["schedules", "定时配置", Clock],
                ] as const
              ).map(([id, label, Icon]) => (
                <button
                  key={id}
                  aria-label={label}
                  title={label}
                  aria-pressed={activeTab === id}
                  className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted aria-pressed:bg-muted aria-pressed:text-foreground"
                  onClick={() => (activeTab === id ? closeDetails() : setActiveTab(id))}
                >
                  <Icon className="size-3.5" />
                </button>
              ))}
            </div>
          </div>
          {isLoading || !dsl ? (
            <div className="grid h-full place-items-center text-xs text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
            </div>
          ) : (
            <WorkflowHighlightContext.Provider value={highlightSet}>
              <ReactFlow
                nodes={rfNodes}
                nodesDraggable={!readOnly}
                nodesConnectable={!readOnly}
                deleteKeyCode={readOnly ? null : "Backspace"}
                onPaneClick={closeDetails}
                minZoom={0.02}
                edges={rfEdges}
                onNodesChange={handleNodesChange}
                onInit={(instance) => {
                  reactFlowRef.current = instance;
                  zoom.current = instance.getZoom();
                }}
                onMoveStart={(event) => {
                  if (event !== null) handleUserViewportInteract();
                }}
                onMove={(_, viewport) => {
                  zoom.current = viewport.zoom;
                }}
                onEdgesChange={onRfEdgesChange}
                onEdgesDelete={handleEdgesDelete}
                isValidConnection={handleIsValidConnection}
                onConnect={handleConnect}
                onNodeClick={(_, node) => handleFocusNode(node.id)}
                nodeTypes={nodeTypes}
                edgeTypes={edgeTypes}
                connectionLineType={ConnectionLineType.Bezier}
                connectionLineStyle={{ stroke: "#6366f1", strokeWidth: 2 }}
                proOptions={{ hideAttribution: true }}
                style={{ background: "transparent" }}
                colorMode={theme}
                fitView
                fitViewOptions={fitViewOptions}
              >
                <WorkflowCanvasBackground containerRef={canvasContainerRef} />
                {guides.length > 0 && <AlignmentGuides guides={guides} />}
                <Controls
                  showInteractive={false}
                  fitViewOptions={fitViewOptions}
                  onZoomIn={handleUserViewportInteract}
                  onZoomOut={handleUserViewportInteract}
                  onFitView={() => setViewportMode("fit")}
                  style={leftOverlayInset ? { marginLeft: `${leftOverlayInset}px` } : undefined}
                  className="transition-[margin] duration-200 ease-out"
                />
                <FitWorkflow
                  layoutKey={layoutRevision + ":" + (seed?.key ?? "")}
                  modeKey={focusMode ? "focus" : "split"}
                  leftInset={leftOverlayInset}
                  rightInset={rightOverlayInset}
                  viewportMode={viewportMode}
                  focusedNodeId={selectedNodeId}
                  focusSeq={focusSeq}
                />
                {showMap && (
                  <WorkflowOverview colors={NODE_MINIMAP_COLORS} onUserInteract={handleUserViewportInteract} />
                )}
              </ReactFlow>
            </WorkflowHighlightContext.Provider>
          )}
        </div>

        {detailPanelOpen && activeTab && (
          <section
            ref={rightInspectorRef}
            aria-label="工作流详情"
            data-wf-canvas-overlay="true"
            className="absolute inset-y-0 right-0 z-20 flex w-[min(27rem,94%)] shrink-0 flex-col border-l border-border bg-background shadow-sm @[720px]:static @[720px]:w-[420px] @[1280px]:w-[440px]"
          >
            <div className="flex items-center justify-between border-b border-border/60 px-4 py-2 text-sm font-medium">
              {{ inspector: "节点配置", state: "共享状态", runs: "运行历史", versions: "版本管理", schedules: "定时配置" }[activeTab]}
              <button aria-label="关闭详情" className="rounded-lg p-1 hover:bg-muted" onClick={closeDetails}>
                <X className="size-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-4 text-xs [overflow-wrap:anywhere]">
              {activeTab === "state" && dsl && (
                <div className="space-y-4" data-testid="workflow-state-panel">
                  <p className="rounded-xl border border-border/70 bg-muted/30 px-2.5 py-2 text-[11px] leading-relaxed text-muted-foreground">
                    定义工作流跨节点、跨循环共享的状态字段（支持覆盖 / 追加 / 合并 Reducer），所有节点均可通过{" "}
                    <code className="font-mono text-[10px]">{`{{state.字段名}}`}</code> 读写。
                  </p>
                  <div className="space-y-2">
                    {Object.entries(dsl.state_schema ?? {}).length === 0 ? (
                      <div className="rounded-xl border border-dashed border-border/80 px-3 py-4 text-center text-[11px] text-muted-foreground">
                        暂无共享状态字段
                      </div>
                    ) : (
                      Object.entries(dsl.state_schema ?? {}).map(([key, fspec]) => (
                        <div
                          key={key}
                          className="flex items-center justify-between gap-2 rounded-xl border border-border/80 px-3 py-2"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono font-medium text-foreground">state.{key}</span>
                              <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                                {fspec.type ?? "string"}
                              </span>
                              <span className="rounded bg-indigo-500/10 px-1 text-[10px] text-indigo-700 dark:text-indigo-300">
                                {{ replace: "覆盖", append: "追加", merge: "合并" }[fspec.reducer ?? "replace"]}
                              </span>
                            </div>
                            {fspec.description && (
                              <div className="mt-0.5 truncate text-[11px] text-muted-foreground">{fspec.description}</div>
                            )}
                          </div>
                          {!readOnly && (
                            <button
                              type="button"
                              aria-label={`删除状态字段 ${key}`}
                              onClick={() => {
                                const rest = { ...(dsl.state_schema ?? {}) };
                                delete rest[key];
                                commitDsl({ ...dsl, state_schema: rest });
                              }}
                              className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                            >
                              <X className="size-3.5" />
                            </button>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                  {!readOnly && (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        const clean = newStateKey.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
                        if (!clean) return;
                        const defaultVal =
                          newStateType === "list"
                            ? []
                            : newStateType === "json"
                              ? {}
                              : newStateType === "number"
                                ? 0
                                : newStateType === "boolean"
                                  ? false
                                  : "";
                        commitDsl({
                          ...dsl,
                          state_schema: {
                            ...(dsl.state_schema ?? {}),
                            [clean]: {
                              type: newStateType,
                              reducer: newStateReducer,
                              default: defaultVal,
                              description: newStateDesc.trim(),
                            },
                          },
                        });
                        setNewStateKey("");
                        setNewStateDesc("");
                      }}
                      className="space-y-2 rounded-xl border border-border/80 bg-muted/20 p-3"
                    >
                      <div className="font-medium text-foreground">添加共享状态字段</div>
                      <input
                        type="text"
                        aria-label="状态字段名"
                        placeholder="字段名（如 draft / retry_notes）"
                        value={newStateKey}
                        onChange={(e) => setNewStateKey(e.target.value)}
                        className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs"
                      />
                      <div className="grid grid-cols-2 gap-2">
                        <SelectMenu
                          ariaLabel="状态字段类型"
                          value={newStateType}
                          onChange={(v) => setNewStateType(v as NonNullable<WorkflowStateFieldSpec["type"]>)}
                          options={[
                            { value: "string", label: "文本" },
                            { value: "number", label: "数字" },
                            { value: "boolean", label: "布尔" },
                            { value: "list", label: "列表" },
                            { value: "json", label: "JSON 对象" },
                          ]}
                          className="h-7 w-full text-xs"
                        />
                        <SelectMenu
                          ariaLabel="状态写入方式"
                          value={newStateReducer}
                          onChange={(v) => setNewStateReducer(v as NonNullable<WorkflowStateFieldSpec["reducer"]>)}
                          options={[
                            { value: "replace", label: "覆盖 (replace)" },
                            { value: "append", label: "追加 (append)" },
                            { value: "merge", label: "合并 (merge)" },
                          ]}
                          className="h-7 w-full text-xs"
                        />
                      </div>
                      <input
                        type="text"
                        aria-label="状态字段说明"
                        placeholder="用途说明（可选）"
                        value={newStateDesc}
                        onChange={(e) => setNewStateDesc(e.target.value)}
                        className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                      />
                      <button
                        type="submit"
                        disabled={!newStateKey.trim()}
                        className="w-full rounded-lg bg-foreground py-1.5 text-xs font-medium text-background disabled:opacity-40"
                      >
                        添加状态字段
                      </button>
                    </form>
                  )}
                </div>
              )}

              {activeTab === "inspector" && selectedSpec && dsl && (
                <WorkflowNodeInspector
                  session={session}
                  workflowId={workflowId}
                  dsl={dsl}
                  spec={selectedSpec}
                  readOnly={readOnly}
                  scopedVariables={scopedVariables}
                  incomingSources={incomingSources}
                  nodeIssues={validationSummary.byNode.get(selectedSpec.id) ?? []}
                  selectedRunNode={selectedRunNode}
                  selectedRunId={resolvedRunId}
                  requestedSectionTab={inspectorSectionReq}
                  onUpdateNode={updateSelectedNode}
                  onCommitDsl={commitDsl}
                  onSelectNode={handleFocusNode}
                  onHoverFocus={setHoverFocus}
                  onCloseDetails={closeDetails}
                  onDeleteNode={handleDeleteNode}
                  onOpenStepPicker={(loc) => {
                    stepPickerFromHoverRef.current = false;
                    setStepPicker(loc);
                  }}
                  onResumeFailed={(nodeId) => void handleResumeFailed(nodeId)}
                  onDownloadFile={(fileId) => void downloadFile(fileId)}
                />
              )}

              {activeTab === "runs" && (
                <div className="space-y-3">
                  <div className="space-y-2">
                    {runs.length === 0 ? (
                      <p className="py-6 text-center text-muted-foreground">暂无执行历史，点击右上角试运行或运行。</p>
                    ) : (
                      runs.map((r) => {
                        const st = workflowStatusMeta(r.status);
                        return (
                          <button
                            key={r.workflow_run_id}
                            type="button"
                            onClick={() => setActiveRunId(r.workflow_run_id)}
                            className={`flex w-full cursor-pointer items-center justify-between rounded-xl border px-3 py-2 text-left transition-colors ${
                              resolvedRunId === r.workflow_run_id
                                ? "border-indigo-500/50 bg-indigo-500/5"
                                : "border-border hover:bg-muted/50"
                            }`}
                          >
                            <div>
                              <div className="font-medium text-foreground">
                                {r.trigger_type === "test"
                                  ? "试运行"
                                  : r.trigger_type === "schedule"
                                    ? "定时触发"
                                    : "手动运行"}
                              </div>
                              <div className="text-[11px] text-muted-foreground">
                                {new Date(r.created_at).toLocaleString()}
                              </div>
                            </div>
                            <span className={`font-medium ${st.tone}`}>{st.label}</span>
                          </button>
                        );
                      })
                    )}
                  </div>

                  {runDetail && (runDetail.nodes?.length ?? 0) > 0 && (
                    <div className="space-y-2 border-t border-border/60 pt-3" data-testid="workflow-run-node-logs">
                      <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                        <span>节点运行日志</span>
                        <span className="font-mono text-[10px]">Run #{runDetail.workflow_run_id.slice(-6)}</span>
                      </div>
                      <div className="space-y-1.5">
                        {(runDetail.nodes ?? []).map((nr) => {
                          const nodeSpec = dsl?.nodes.find((n) => n.id === nr.node_id);
                          const st = workflowStatusMeta(nr.status);
                          const lastLog = nr.logs && nr.logs.length > 0 ? nr.logs[nr.logs.length - 1] : null;
                          return (
                            <button
                              key={nr.node_run_id}
                              type="button"
                              onClick={() => {
                                setSelectedNodeId(nr.node_id);
                                setActiveTab("inspector");
                                setInspectorSectionReq((prev) => ({
                                  tab: "execution",
                                  seq: (prev?.seq ?? 0) + 1,
                                }));
                              }}
                              className="w-full cursor-pointer rounded-xl border border-border/70 bg-muted/20 px-2.5 py-2 text-left transition-colors hover:border-indigo-500/40 hover:bg-muted/40"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="truncate font-medium text-foreground">
                                  {nodeSpec?.title || nr.node_id}
                                </span>
                                <span className={`shrink-0 text-[10.5px] font-medium ${st.tone}`}>{st.label}</span>
                              </div>
                              {lastLog && (
                                <div className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
                                  {lastLog.message}
                                </div>
                              )}
                              {nr.logs && nr.logs.length > 0 && (
                                <div className="mt-0.5 text-[10px] text-muted-foreground/75">
                                  共 {nr.logs.length} 条日志 · 点击查看详情
                                </div>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {activeTab === "versions" && (
                <div className="space-y-2">
                  {!workflow?.versions || workflow.versions.length === 0 ? (
                    <p className="py-6 text-center text-muted-foreground">
                      尚未发布版本，点击右上角「发布」即可固化当前草稿。
                    </p>
                  ) : (
                    workflow.versions.map((ver) => {
                      const isPublished = workflow.published_version_id === ver.version_id;
                      return (
                        <div
                          key={ver.version_id}
                          className={`flex items-center justify-between rounded-xl border px-3 py-2 ${
                            isPublished ? "border-emerald-500/40 bg-emerald-500/5" : "border-border"
                          }`}
                        >
                          <div>
                            <div className="flex items-center gap-2 font-medium text-foreground">
                              <span>v{ver.version_num}</span>
                              {isPublished && (
                                <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                                  当前发布版
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 text-[11px] text-muted-foreground">
                              {Array.isArray(ver.dsl?.nodes) ? `${ver.dsl.nodes.length} 个节点 · ` : ""}
                              {new Date(ver.created_at).toLocaleString()}
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={blocked || workflow.archived}
                            onClick={() => {
                              setActiveTab("runs");
                              void handleStartRun("manual", ver.version_id);
                            }}
                            className="rounded-lg border border-border px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-muted disabled:opacity-40"
                          >
                            运行此版本
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              )}

              {activeTab === "schedules" && (
                <div className="space-y-3">
                  <form
                    onSubmit={(e) => void handleCreateSchedule(e)}
                    className="flex flex-wrap items-end gap-2 rounded-xl border border-border p-3"
                  >
                    <label className="min-w-[120px] flex-1 space-y-1">
                      <span className="text-muted-foreground">名称</span>
                      <input
                        type="text"
                        value={schedName}
                        onChange={(e) => setSchedName(e.target.value)}
                        placeholder="例如：每周五周报"
                        className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs"
                      />
                    </label>
                    <div className="min-w-[130px] space-y-1">
                      <span className="block text-muted-foreground">周期</span>
                      <SelectMenu
                        ariaLabel="定时周期"
                        value={schedPreset}
                        onChange={(val) => setSchedPreset(val as "daily" | "weekly" | "custom")}
                        options={[
                          { value: "weekly", label: "每周五 17:00" },
                          { value: "daily", label: "每日 09:00" },
                          { value: "custom", label: "自定义 Cron" },
                        ]}
                        className="h-7 w-full text-xs"
                      />
                    </div>
                    {schedPreset === "custom" && (
                      <label className="w-28 space-y-1">
                        <span className="text-muted-foreground">Cron</span>
                        <input
                          type="text"
                          value={schedCron}
                          onChange={(e) => setSchedCron(e.target.value)}
                          className="w-full rounded-lg border border-border bg-background px-2 py-1 font-mono text-xs"
                        />
                      </label>
                    )}
                    <label className="w-32 space-y-1">
                      <span className="text-muted-foreground">时区</span>
                      <input
                        type="text"
                        value={schedTz}
                        onChange={(e) => setSchedTz(e.target.value)}
                        className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs"
                      />
                    </label>
                    <button
                      type="submit"
                      disabled={busy !== null}
                      className="rounded-lg bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white enabled:hover:bg-neutral-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900 dark:enabled:hover:bg-neutral-200"
                    >
                      添加定时
                    </button>
                  </form>

                  {schedules.map((sc) => (
                    <div
                      key={sc.schedule_id}
                      className="flex items-center justify-between rounded-xl border border-border px-3 py-2"
                    >
                      <div>
                        <div className="font-medium text-foreground">{sc.name}</div>
                        <div className="text-[11px] text-muted-foreground">
                          {sc.cron_expr || sc.schedule_type} · {sc.timezone} · 状态：
                          {sc.status === "active" ? "运行中" : sc.status === "paused" ? "已暂停" : "已撤销"}
                        </div>
                      </div>
                      <div className="flex items-center gap-1">
                        {sc.status !== "revoked" && (
                          <button
                            type="button"
                            onClick={() =>
                              void workflowsApi(session)
                                .updateSchedule(sc.schedule_id, {
                                  status: sc.status === "active" ? "paused" : "active",
                                })
                                .then(() => refetchSchedules())
                            }
                            className="rounded-lg border border-border p-1.5 hover:bg-muted"
                            title={sc.status === "active" ? "暂停" : "恢复"}
                          >
                            {sc.status === "active" ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            void workflowsApi(session)
                              .deleteSchedule(sc.schedule_id)
                              .then(() => refetchSchedules())
                          }
                          className="rounded-lg border border-border p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                          title="删除定时任务"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        )}
      </div>
    </aside>
  );
}
