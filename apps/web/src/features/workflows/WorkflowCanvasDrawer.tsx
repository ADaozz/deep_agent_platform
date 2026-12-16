"use client";

import { WorkflowSchedulePanel } from "./WorkflowSchedulePanel";
import { WorkflowVersionSwitcher } from "./WorkflowVersionSwitcher";
import { workflowQueries, useWorkflowCatalog } from "./workflowQueries";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEdge,
  ConnectionLineType,
  Controls,
  ReactFlow,
  type Connection,
  type Edge,
  type Node,
  type NodeChange,
  type NodePositionChange,
  type ReactFlowInstance,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import {
  AlertTriangle,
  Clock,
  Download,
  History,
  Layers,
  LayoutGrid,
  Loader2,
  Maximize2,
  Minimize2,
  Paperclip,
  Play,
  Plus,
  Redo2,
  Map as MapIcon,
  ShieldCheck, Undo2,
  Upload,
  X
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  buildWorkflowGraph,
  canDeleteNode,
  cloneNodeSpec,
  computeEdgePathRoles,
  incomingNodes,
  canConnect,
  computeHoverHighlight,
  conditionBranchesOf,
  connectSteps,
  fallbackPosition,
  NODE_ICON_TONES,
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
  type WorkflowDSL,
  type WorkflowNodeRunItem,
  type WorkflowNodeSpec,
  type WorkflowNodeType,
  type WorkflowStateFieldSpec,
  uploadLibraryFile,
  workflowsApi,
} from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { nodeTypeIcon, workflowStatusMeta } from "./WorkflowCard";
import "@xyflow/react/dist/style.css";
import { runElkLayout } from "./workflowLayout";
import { WorkflowDataEdge, type FlowEdgeData } from "./WorkflowDataEdge";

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
  subworkflow: "#f43f5e",
  output: "#14b8a6",
};

const nodeTypes = { workflowNode: WorkflowNodeCard };
const edgeTypes = { workflowEdge: WorkflowDataEdge };

interface CanvasProps {
  session: AuthSession;
  workflowId: string;
  initialRunId?: string | null;
  initialNodeId?: string | null;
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
}

// A switch of tenant, principal, or workflow must not carry unsaved state to a different resource.
export function WorkflowCanvasDrawer(props: CanvasProps) {
  const { session, workflowId } = props;
  return <WorkflowCanvas key={`${session.tenantId}:${session.principalId}:${workflowId}`} {...props} />;
}

function WorkflowCanvas({
  session,
  workflowId,
  initialRunId = null,
  initialNodeId = null,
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
}: CanvasProps) {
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
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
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
  const [reviewFieldValues, setReviewFieldValues] = useState<Record<string, string>>({});
  const [reviewAttachments, setReviewAttachments] = useState<Array<{ file_id: string; filename: string }>>([]);
  const [uploadingReviewFile, setUploadingReviewFile] = useState(false);
  const reviewFileInputRef = useRef<HTMLInputElement | null>(null);
  const copiedNodeRef = useRef<WorkflowNodeSpec | null>(null);
  const pasteCountRef = useRef(0);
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
  const [rfNodes, setRfNodes, onRfNodesChange] = useNodesState<Node<FlowNodeData>>([]);
  const [rfEdges, setRfEdges, onRfEdgesChange] = useEdgesState<Edge<FlowEdgeData>>([]);
  const latestDsl = useRef(dsl);
  React.useLayoutEffect(() => {
    latestDsl.current = dsl;
  }, [dsl]);
  const layoutSeededRef = useRef<string | null>(null);

  const { data: workflow, isLoading } = useQuery({
    ...workflowQueries(session, workflowId).detail,
    staleTime: 5_000,
  });

  const { data: runs = [], refetch: refetchRuns } = useQuery({
    ...workflowQueries(session, workflowId).runs(20),
    refetchInterval: 4000,
  });

  const resolvedRunId = activeRunId ?? runs[0]?.workflow_run_id ?? null;

  const { data: runDetail, refetch: refetchRunDetail } = useQuery({
    queryKey: ["workflow-run-detail", session.tenantId, resolvedRunId, session.principalId],
    queryFn: () => workflowsApi(session).getRun(resolvedRunId!),
    enabled: Boolean(resolvedRunId),
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === "RUNNING" || st === "PENDING" || st === "READY" ? 2000 : false;
    },
  });

  const versions = useMemo(() => workflow?.versions ?? [], [workflow?.versions]);
  const viewingVersion = useMemo(
    () => (selectedVersionId ? (versions.find((v) => v.version_id === selectedVersionId) ?? null) : null),
    [selectedVersionId, versions],
  );
  const isViewingVersion = Boolean(viewingVersion);
  const activeDsl = viewingVersion ? viewingVersion.dsl : dsl;

  const hasLlmNodes = Boolean(activeDsl?.nodes.some((n) => n.type === "llm"));
  const hasKnowledgeNodes = Boolean(activeDsl?.nodes.some((n) => n.type === "knowledge"));

  const { models: catalogModels, knowledgeSpaces: catalogSpaces } = useWorkflowCatalog(
    session, hasLlmNodes, hasKnowledgeNodes,
  );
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

  const graph = useMemo(() => (activeDsl ? buildWorkflowGraph(activeDsl) : null), [activeDsl]);
  const edgePathRoles = useMemo(
    () => (activeDsl && graph ? computeEdgePathRoles(activeDsl, graph) : new Map()),
    [activeDsl, graph],
  );
  const highlightSet = useMemo(
    () => (activeDsl && graph ? computeHoverHighlight(activeDsl, hoverFocus, graph) : null),
    [activeDsl, hoverFocus, graph],
  );

  const handleFocusNode = useCallback((nodeId: string) => {
    setStepPicker(null);
    setHoverFocus(null);
    setSelectedNodeId(nodeId);
    setActiveTab("inspector");
    setInspectorSectionReq((prev) => ({ tab: "basic", seq: (prev?.seq ?? 0) + 1 }));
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

  // Sync external initialRunId / initialNodeId changes (e.g. clicking an Attention item)
  useEffect(() => {
    if (initialRunId) {
      setActiveRunId(initialRunId);
      setActiveTab("runs");
    }
    if (initialNodeId) {
      setSelectedNodeId(initialNodeId);
      setViewportMode("focus");
      setFocusSeq((s) => s + 1);
    }
  }, [initialRunId, initialNodeId]);

  const commitDsl = useCallback(
    (next: WorkflowDSL) => {
      if (agentBusy || workflow?.archived || isViewingVersion) return;
      if (dsl) setUndoStack((u) => [...u.slice(-24), dsl]);
      setDsl(next);
      setRedoStack([]);
      setDirty(true);
    },
    [agentBusy, workflow?.archived, isViewingVersion, dsl],
  );

  const handleSelectVersion = useCallback((versionId: string | null) => {
    setSelectedVersionId(versionId);
    setStepPicker(null);
    setHoverFocus(null);
    setViewportMode("fit");
    setLayoutRevision((v) => v + 1);
  }, []);

  const handleRestoreVersionToDraft = useCallback(
    (ver: { version_num: number; dsl: WorkflowDSL }) => {
      if (agentBusy || workflow?.archived) return;
      if (dsl) setUndoStack((u) => [...u.slice(-24), dsl]);
      const cloned = JSON.parse(JSON.stringify(ver.dsl)) as WorkflowDSL;
      setDsl(cloned);
      setRedoStack([]);
      setDirty(true);
      setSelectedVersionId(null);
      setViewportMode("fit");
      setLayoutRevision((v) => v + 1);
      setStatusMessage(`已将版本 v${ver.version_num} 恢复至当前草稿`);
    },
    [agentBusy, workflow?.archived, dsl],
  );

  const handleRenameVersion = useCallback(
    async (versionId: string, name: string) => {
      try {
        const updated = await workflowsApi(session).renameVersion(workflowId, versionId, name);
        const key = workflowQueries(session, workflowId).detail.queryKey;
        queryClient.setQueryData(key, (prev: typeof workflow) => {
          if (!prev) return prev;
          return {
            ...prev,
            versions: (prev.versions ?? []).map((v) =>
              v.version_id === versionId ? { ...v, name: updated.name ?? "" } : v,
            ),
          };
        });
        void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
        setStatusMessage(
          updated.name
            ? `版本 v${updated.version_num} 已命名为「${updated.name}」`
            : `已重置版本 v${updated.version_num} 名称`,
        );
      } catch (err) {
        setStatusMessage(err instanceof Error ? err.message : "修改版本名称失败");
        throw err;
      }
    },
    [queryClient, session, workflowId],
  );

  const handleUndo = useCallback(() => {
    if (!undoStack.length || !dsl) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((u) => u.slice(0, -1));
    setRedoStack((r) => [...r, dsl]);
    setDsl(prev);
    setDirty(true);
  }, [dsl, undoStack]);

  const handleRedo = useCallback(() => {
    if (!redoStack.length || !dsl) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((r) => r.slice(0, -1));
    setUndoStack((u) => [...u, dsl]);
    setDsl(next);
    setDirty(true);
  }, [dsl, redoStack]);

  const handleDeleteNode = useCallback(
    (nodeId: string) => {
      if (!dsl) return;
      if (!canDeleteNode(dsl, nodeId)) {
        setStatusMessage("输入节点为工作流起点，不可删除");
        return;
      }
      commitDsl({
        ...dsl,
        nodes: dsl.nodes.filter((n) => n.id !== nodeId),
        edges: dsl.edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
      });
      setSelectedNodeId((cur) => (cur === nodeId ? null : cur));
    },
    [commitDsl, dsl],
  );

  const handleEditLoopEdge = useCallback(
    (edgeIndex: number) => {
      const current = latestDsl.current;
      const edge = current?.edges[edgeIndex];
      if (!edge) return;
      setStepPicker(null);
      setHoverFocus(null);
      setSelectedNodeId(edge.source);
      setActiveTab("inspector");
      setInspectorSectionReq((prev) => ({ tab: "advanced", seq: (prev?.seq ?? 0) + 1 }));
      setViewportMode("focus");
      setFocusSeq((s) => s + 1);
    },
    [],
  );

  const nodeRunMap = useMemo(() => {
    const map = new Map<string, WorkflowNodeRunItem>();
    for (const nr of runDetail?.nodes ?? []) {
      map.set(nr.node_id, nr);
    }
    return map;
  }, [runDetail]);

  // Generate display coordinates only. Opening an unpositioned branch must not write a draft.
  const graphKey = JSON.stringify([activeDsl?.nodes.map((node) => node.id), activeDsl?.edges]);
  const [seed, setSeed] = useState<{ key: string; positions: Map<string, { x: number; y: number }> } | null>(null);
  useEffect(() => {
    if (!activeDsl || seed?.key === graphKey || activeDsl.nodes.some((node) => node.position)) return;
    if (new Set(activeDsl.edges.map((edge) => edge.source)).size === activeDsl.edges.length) return;
    let cancelled = false;
    void runElkLayout(activeDsl)
      .then((positions) => {
        if (!cancelled) setSeed({ key: graphKey, positions });
      })
      .catch(() => {
        /* Keep the linear fallback if layout is unavailable. */
      });
    return () => {
      cancelled = true;
    };
  }, [graphKey, activeDsl, seed]);

  const readOnly = agentBusy || !!workflow?.archived || isViewingVersion;

  const validationSummary = useMemo(
    () =>
      buildWorkflowValidationSummary(
        activeDsl,
        isViewingVersion ? undefined : workflow?.validation?.issues,
        isViewingVersion ? false : dirty,
        graph,
      ),
    [activeDsl, isViewingVersion, workflow?.validation?.issues, dirty, graph],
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

  // Build React Flow nodes & edges whenever active DSL or run overlay updates.
  // Preserve existing React Flow node internals (measured, dragging) so updates NEVER flash/re-measure.
  useEffect(() => {
    if (!activeDsl || !graph) return;
    setRfNodes((prevNodes) => {
      const prevById = new Map(prevNodes.map((n) => [n.id, n]));
      return activeDsl.nodes.map((spec, idx) => {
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
            dsl: activeDsl,
            graph,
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

    const nodeById = graph.byId;
    const nextEdges: Edge<FlowEdgeData>[] = activeDsl.edges.map((e, idx) => {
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
      const pathRole = edgePathRoles.get(idx) ?? (isLoopBack ? "loop_back" : "trunk");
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
          pathRole,
          maxIterations: e.max_iterations,
          loopCondition: e.loop_condition ?? null,
          flowState,
          readOnly,
          onInsert: (edgeIndex: number) => setStepPicker({ edgeIndex }),
          onRemove: handleRemoveEdgeAt,
          onEditLoop: handleEditLoopEdge,
        },
      };
    });

    setRfEdges(nextEdges);
  }, [
    activeDsl,
    graph,
    edgePathRoles,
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
    handleEditLoopEdge,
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
      return canConnect(dsl, conn.source, conn.target, branch, "normal", graph ?? undefined);
    },
    [dsl, resolveConnectionBranch, graph],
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
    if (active) setHoverFocus(null);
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
    setInspectorSectionReq((prev) => ({ tab: "basic", seq: (prev?.seq ?? 0) + 1 }));
  };

  const {
    saving,
    error: saveError,
    flush,
  } = useWorkflowAutosave(dirty ? dsl : null, async (snapshot) => {
    const key = workflowQueries(session, workflowId).detail.queryKey;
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
    if (isViewingVersion) return;
    setBusy("publish");
    setStatusMessage(null);
    try {
      if (dirty) {
        const flushed = await flush();
        if (!flushed) {
          setStatusMessage("草稿保存失败，无法发布");
          return;
        }
      }
      const ver = await workflowsApi(session).publish(workflowId);
      setStatusMessage(`已发布版本 v${ver.version_num}`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] }),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] }),
      ]);
      onWorkflowChanged?.();
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "发布失败");
    } finally {
      setBusy(null);
    }
  };

  const handleStartRun = async (
    triggerType: "test" | "manual",
    versionId = viewingVersion?.version_id ?? workflow?.published_version_id,
  ) => {
    if (!activeDsl) return;
    const actionLabel = "运行";
    const runInputs = await collectInputs(modal, session, activeDsl, actionLabel);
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
        void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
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
    const trimmedReason = reviewComment.trim();
    const pending = waitingNode?.pending_interaction;
    if (action === "reject" && Boolean(pending?.require_reason_on_reject) && !trimmedReason) {
      setStatusMessage("请填写拒绝审核原因后再提交");
      return;
    }
    setBusy("review");
    setStatusMessage(null);
    try {
      const resolvedAction = action ?? (approved ? "approve" : "reject");
      const fallbackText =
        resolvedAction === "skip" ? "已跳过" : approved ? "确认通过" : "拒绝执行";
      await workflowsApi(session).respondReview(resolvedRunId, nodeId, {
        approved,
        action: resolvedAction,
        comment: trimmedReason || fallbackText,
        reason: trimmedReason || fallbackText,
        values: reviewFieldValues,
        attachment_file_ids: reviewAttachments.map((a) => a.file_id),
      });
      setReviewComment("");
      setReviewFieldValues({});
      setReviewAttachments([]);
      const onRejectContinue = String(pending?.on_reject ?? "cancel") === "continue";
      setStatusMessage(
        resolvedAction === "skip"
          ? "已跳过并继续执行"
          : approved
            ? "已批准继续执行"
            : onRejectContinue
              ? "已提交驳回结果，流程将沿下游分支继续"
              : "已拒绝并终止流程",
      );
      await refetchRunDetail();
      await refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "提交失败");
    } finally {
      setBusy(null);
    }
  };

  const handleUploadReviewAttachment = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploadingReviewFile(true);
    try {
      const uploaded: Array<{ file_id: string; filename: string }> = [];
      for (const file of Array.from(files).slice(0, 5)) {
        const saved = await uploadLibraryFile(session, file);
        uploaded.push({ file_id: saved.file_id, filename: saved.filename });
      }
      setReviewAttachments((prev) => {
        const seen = new Set(prev.map((a) => a.file_id));
        return [...prev, ...uploaded.filter((u) => !seen.has(u.file_id))];
      });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "上传审核附件失败");
    } finally {
      setUploadingReviewFile(false);
      if (reviewFileInputRef.current) reviewFileInputRef.current.value = "";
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

  const selectedSpec = activeDsl?.nodes.find((n) => n.id === selectedNodeId) ?? null;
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
  const blocked = !!busy || !activeDsl || !!activeExecution || agentBusy || (!isViewingVersion && (dirty || saving));
  const publishDisabled = !!busy || !dsl || !!activeExecution || agentBusy || saving || hasValidationErrors || isViewingVersion;
  const showMap =
    mapOverride ??
    (rfNodes.length >= 8 || (rfNodes.length >= 5 && new Set(rfEdges.map((edge) => edge.source)).size < rfEdges.length));
  const closeDetails = useCallback(() => {
    setActiveTab(null);
    setSelectedNodeId(null);
    setStepPicker(null);
    setViewportMode((m) => (m === "focus" ? "manual" : m));
  }, []);

  // Unified canvas keyboard shortcuts: Ctrl/Cmd+Z (undo), Ctrl/Cmd+Y or Shift+Z (redo),
  // Ctrl/Cmd+C (copy node), Ctrl/Cmd+V (paste node), Delete/Backspace (delete selected edge/node), Escape.
  useEffect(() => {
    const isEditableTarget = (el: EventTarget | null): boolean => {
      if (!(el instanceof HTMLElement)) return false;
      if (el.closest('[role="dialog"]')) return true;
      const tag = el.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
      return el.isContentEditable || Boolean(el.closest('[contenteditable="true"]'));
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (isEditableTarget(e.target)) return;
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();

      if (key === "escape") {
        if (stepPicker) {
          e.preventDefault();
          setStepPicker(null);
        } else if (isFullscreen) {
          e.preventDefault();
          setIsFullscreen(false);
        } else if (selectedNodeId || activeTab) {
          e.preventDefault();
          closeDetails();
        }
        return;
      }

      if (readOnly || !dsl) return;

      if (mod && key === "z" && !e.shiftKey) {
        if (undoStack.length > 0) {
          e.preventDefault();
          handleUndo();
        }
        return;
      }

      if ((mod && key === "y") || (mod && e.shiftKey && key === "z")) {
        if (redoStack.length > 0) {
          e.preventDefault();
          handleRedo();
        }
        return;
      }

      if (mod && key === "c" && !e.shiftKey && !e.altKey) {
        if (!selectedNodeId) return;
        const sel = dsl.nodes.find((n) => n.id === selectedNodeId);
        if (!sel) return;
        if (sel.type === "input") {
          setStatusMessage("输入节点不可复制");
          return;
        }
        e.preventDefault();
        copiedNodeRef.current = JSON.parse(JSON.stringify(sel)) as WorkflowNodeSpec;
        pasteCountRef.current = 0;
        setStatusMessage(`已复制节点「${sel.title || nodeLabels[sel.type]}」`);
        return;
      }

      if (mod && key === "v" && !e.shiftKey && !e.altKey) {
        const clip = copiedNodeRef.current;
        if (!clip) return;
        e.preventDefault();
        pasteCountRef.current += 1;
        const shift = 48 * pasteCountRef.current;
        const res = cloneNodeSpec(dsl, clip, { x: shift, y: shift });
        if (!res) {
          setStatusMessage("无法粘贴该节点");
          return;
        }
        commitDsl(res.dsl);
        setSelectedNodeId(res.clonedId);
        setActiveTab("inspector");
        setStatusMessage(`已粘贴节点「${clip.title || nodeLabels[clip.type]} (副本)」`);
        return;
      }

      if (e.key === "Delete" || e.key === "Backspace") {
        const selectedEdges = rfEdges.filter((edge) => edge.selected);
        if (selectedEdges.length > 0) {
          e.preventDefault();
          handleEdgesDelete(selectedEdges);
          return;
        }
        if (selectedNodeId) {
          e.preventDefault();
          handleDeleteNode(selectedNodeId);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    activeTab,
    closeDetails,
    commitDsl,
    dsl,
    handleDeleteNode,
    handleEdgesDelete,
    handleRedo,
    handleUndo,
    isFullscreen,
    readOnly,
    redoStack.length,
    rfEdges,
    selectedNodeId,
    stepPicker,
    undoStack.length,
  ]);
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
    () => (activeDsl && graph && selectedSpec ? variablesFor(activeDsl, selectedSpec.id, graph) : []),
    [activeDsl, graph, selectedSpec],
  );
  const incomingSources = useMemo(
    () => (graph && selectedSpec ? incomingNodes(graph, selectedSpec.id, false) : []),
    [graph, selectedSpec],
  );
  const stepPickerContextLabel = useMemo(() => {
    if (!stepPicker || !activeDsl) return null;
    if (stepPicker.edgeIndex !== undefined) {
      const edge = activeDsl.edges[stepPicker.edgeIndex];
      if (!edge) return "在连线上插入节点";
      const src = activeDsl.nodes.find((n) => n.id === edge.source);
      const tgt = activeDsl.nodes.find((n) => n.id === edge.target);
      const b = src?.type === "condition" ? branchOf(edge.condition_label) : undefined;
      return `插入到 ${src?.title || edge.source}${b ? ` (${branchLabels[b]})` : ""} → ${tgt?.title || edge.target}`;
    }
    if (stepPicker.source) {
      const src = activeDsl.nodes.find((n) => n.id === stepPicker.source);
      return `从「${src?.title || stepPicker.source}」${stepPicker.branch ? `（${branchLabels[stepPicker.branch]}）` : ""}添加下游节点`;
    }
    return null;
  }, [activeDsl, stepPicker]);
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

  const message = statusMessage && <span role="status" className="max-w-48 break-words text-muted-foreground">{statusMessage}</span>;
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
              {activeDsl?.name || workflow?.name || "流程画布"}
            </h2>
            {workflow && (
              workflow.published_version_id ? (
                <div className="flex shrink-0 items-center gap-1.5">
                  <span className="whitespace-nowrap rounded-md bg-emerald-500/10 px-1.5 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                    已发布
                  </span>
                  <span className="whitespace-nowrap rounded-md border border-border/75 bg-foreground/[0.04] px-1.5 py-0.5 font-mono text-[10.5px] font-medium tabular-nums text-foreground/80">
                    v{workflow.latest_version_num}
                  </span>
                </div>
              ) : (
                <span className="shrink-0 whitespace-nowrap rounded-md bg-muted px-1.5 py-0.5 text-[10.5px] text-muted-foreground">
                  草稿
                </span>
              )
            )}
            {statusIndicators}
          </div>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-xs">
        {embedded && !statusHost ? statusIndicators : null}
        {message}
        {workflow && (
          <WorkflowVersionSwitcher
            versions={versions}
            selectedVersionId={selectedVersionId}
            publishedVersionId={workflow.published_version_id}
            dirty={dirty}
            disabled={busy !== null}
            canRename={!workflow.archived}
            onSelectVersion={handleSelectVersion}
            onRenameVersion={handleRenameVersion}
          />
        )}
        {!workflow?.archived && (
          <>
            <button
              type="button"
              title={isViewingVersion ? "切回当前草稿后可发布新版本" : "将当前草稿固化为新的发布版本"}
              disabled={publishDisabled}
              onClick={() => void handlePublish()}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-border px-2.5 py-1.5 text-xs enabled:hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Upload className="size-3.5 shrink-0" /> 发布
            </button>
            <button
              type="button"
              title={
                viewingVersion
                  ? `按版本 v${viewingVersion.version_num} 运行`
                  : workflow?.published_version_id
                    ? `按已发布版本 v${workflow.latest_version_num} 运行`
                    : "发布当前草稿并运行"
              }
              disabled={blocked || hasValidationErrors}
              onClick={() => void handleStartRun("manual")}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg bg-neutral-900 px-2.5 py-1.5 text-xs font-medium text-white enabled:hover:bg-neutral-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900 dark:enabled:hover:bg-neutral-200"
            >
              <Play className="size-3.5 shrink-0" /> 运行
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
            : "fixed inset-y-0 right-0 z-40 flex h-full w-full shrink-0 flex-col border-l border-border bg-[var(--wf-canvas-bg)] shadow-xl lg:static lg:z-auto lg:w-[min(54vw,660px)] lg:shadow-none xl:w-[min(52vw,760px)]"
      }
    >
      {embedded ? (
        <>
          {statusHost && createPortal(statusIndicators, statusHost)}
          {actionHost ? createPortal(actions, actionHost) : message}
        </>
      ) : (
        actions
      )}

      {viewingVersion && (
        <div
          data-testid="workflow-version-preview-banner"
          data-wf-canvas-overlay="true"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-indigo-500/25 bg-indigo-500/[0.06] px-4 py-1.5 text-xs"
        >
          <div className="flex min-w-0 items-center gap-2 text-indigo-800 dark:text-indigo-200">
            <span className="shrink-0 rounded-md border border-indigo-500/30 bg-background/80 px-1.5 py-0.5 font-mono text-[10.5px] font-medium tabular-nums">
              v{viewingVersion.version_num}
            </span>
            <span className="truncate font-medium">
              {viewingVersion.name?.trim() || `版本 v${viewingVersion.version_num}`}
            </span>
            <span className="shrink-0 text-[11px] text-indigo-700/80 dark:text-indigo-300/80">只读快照</span>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {!workflow?.archived && (
              <button
                type="button"
                data-testid="workflow-restore-version-btn"
                onClick={() => handleRestoreVersionToDraft(viewingVersion)}
                className="cursor-pointer rounded-lg border border-indigo-500/35 bg-background px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-500/10 dark:text-indigo-300"
              >
                恢复为草稿
              </button>
            )}
            <button
              type="button"
              data-testid="workflow-back-to-draft-btn"
              onClick={() => handleSelectVersion(null)}
              className="cursor-pointer rounded-lg bg-foreground px-2.5 py-1 text-[11px] font-medium text-background hover:opacity-90"
            >
              返回草稿
            </button>
          </div>
        </div>
      )}

      {waitingNode && (() => {
        const pending = waitingNode.pending_interaction ?? {};
        const incomingAttachments = Array.isArray(pending.attachments)
          ? (pending.attachments as Array<{ file_id?: string; filename?: string }>).filter((a) => a?.file_id)
          : [];
        const sentNotifications = Array.isArray(pending.notifications)
          ? (pending.notifications as Array<{ label?: string; status?: string; detail?: string }>)
          : [];
        const customFields = Array.isArray(pending.fields)
          ? (pending.fields as Array<{ key?: string; name?: string; label?: string; required?: boolean; placeholder?: string }>)
          : [];
        const allowResponseAtt = pending.allow_response_attachments !== false;
        const requireRejectReason = Boolean(pending.require_reason_on_reject);
        const reviewLeftPadding = Math.max(leftOverlayInset ? leftOverlayInset + 12 : 0, topLeftInset);
        return (
          <div
            data-testid="workflow-human-review-banner"
            data-wf-canvas-overlay="true"
            style={reviewLeftPadding ? { paddingLeft: `${reviewLeftPadding}px` } : undefined}
            className="max-h-[45%] overflow-y-auto border-b border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs transition-[padding] duration-200 ease-out"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-medium text-amber-800 dark:text-amber-300">
                <ShieldCheck className="size-4 shrink-0" />
                等待人工确认：{String(pending.title || waitingNode.node_id)}
              </div>
              {sentNotifications.length > 0 && (
                <div className="flex flex-wrap items-center gap-1 text-[10.5px]">
                  {sentNotifications.map((n, i) => (
                    <span
                      key={i}
                      title={n.detail || undefined}
                      className={`rounded-full px-2 py-0.5 ${
                        n.status === "failed"
                          ? "bg-destructive/15 text-destructive"
                          : "bg-background/80 text-muted-foreground"
                      }`}
                    >
                      {n.status === "failed" ? `通知失败：${n.label}` : `已通知：${n.label}`}
                    </span>
                  ))}
                </div>
              )}
            </div>
            {Boolean(pending.prompt) && (
              <p className="mt-1 whitespace-pre-wrap text-foreground/90">{String(pending.prompt)}</p>
            )}
            {incomingAttachments.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5" data-testid="workflow-review-incoming-attachments">
                <span className="text-[11px] text-muted-foreground">待审核附件：</span>
                {incomingAttachments.map((att) => (
                  <button
                    key={att.file_id}
                    type="button"
                    onClick={() => void downloadFile(String(att.file_id))}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border/80 bg-background px-2 py-1 text-[11px] text-foreground hover:border-indigo-500/50 hover:text-indigo-600 dark:hover:text-indigo-300"
                  >
                    <Download className="size-3 shrink-0" />
                    <span className="max-w-[180px] truncate">{att.filename || att.file_id}</span>
                  </button>
                ))}
              </div>
            )}
            {customFields.length > 0 && (
              <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {customFields.map((f, idx) => {
                  const key = String(f.key || f.name || `field_${idx}`);
                  return (
                    <label key={key} className="space-y-0.5">
                      <span className="text-[10.5px] text-muted-foreground">
                        {f.label || key}
                        {f.required && <span className="ml-0.5 text-destructive">*</span>}
                      </span>
                      <input
                        type="text"
                        value={reviewFieldValues[key] ?? ""}
                        onChange={(e) => setReviewFieldValues((prev) => ({ ...prev, [key]: e.target.value }))}
                        placeholder={f.placeholder || `填写 ${f.label || key}`}
                        className="w-full rounded-lg border border-border bg-background px-2.5 py-1 text-xs"
                      />
                    </label>
                  );
                })}
              </div>
            )}
            {reviewAttachments.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5" data-testid="workflow-review-response-attachments">
                <span className="text-[11px] text-muted-foreground">回传附件：</span>
                {reviewAttachments.map((att) => (
                  <span
                    key={att.file_id}
                    className="inline-flex items-center gap-1 rounded-lg border border-indigo-500/35 bg-background px-2 py-0.5 text-[11px] text-foreground"
                  >
                    <Paperclip className="size-3 shrink-0 text-indigo-500" />
                    <span className="max-w-[160px] truncate">{att.filename}</span>
                    <button
                      type="button"
                      aria-label={`移除回传附件 ${att.filename}`}
                      onClick={() => setReviewAttachments((prev) => prev.filter((a) => a.file_id !== att.file_id))}
                      className="rounded p-0.5 text-muted-foreground hover:text-destructive"
                    >
                      <X className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={reviewComment}
                onChange={(e) => setReviewComment(e.target.value)}
                placeholder={requireRejectReason ? "填写审核意见（拒绝时必填原因）" : "审核意见或拒绝原因（可选）"}
                className="min-w-[160px] flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
              />
              {allowResponseAtt && (
                <>
                  <input
                    ref={reviewFileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) => void handleUploadReviewAttachment(e.target.files)}
                  />
                  <button
                    type="button"
                    disabled={busy !== null || uploadingReviewFile}
                    onClick={() => reviewFileInputRef.current?.click()}
                    title="上传审核回传附件"
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs hover:bg-muted disabled:opacity-50"
                  >
                    {uploadingReviewFile ? <Loader2 className="size-3.5 animate-spin" /> : <Paperclip className="size-3.5" />}
                    附带文件
                  </button>
                </>
              )}
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void handleRespondReview(waitingNode.node_id, false, "reject")}
                className="cursor-pointer rounded-lg border border-border bg-background px-3 py-1.5 text-xs hover:bg-muted"
              >
                拒绝
              </button>
              {Boolean(pending.allow_skip) && (
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void handleRespondReview(waitingNode.node_id, true, "skip")}
                  className="cursor-pointer rounded-lg border border-border bg-background px-3 py-1.5 text-xs hover:bg-muted"
                >
                  跳过
                </button>
              )}
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void handleRespondReview(waitingNode.node_id, true, "approve")}
                className="cursor-pointer rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700"
              >
                确认通过
              </button>
            </div>
          </div>
        );
      })()}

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
                    if (stepPicker && stepPickerFromHoverRef.current) {
                      stepPickerFromHoverRef.current = false;
                      return;
                    }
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
                      className="grid max-h-[min(78vh,38rem)] w-60 grid-cols-1 gap-0.5 overflow-y-auto rounded-xl border border-border bg-background p-1 shadow-md"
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
                            <span
                              className={`flex size-7 shrink-0 items-center justify-center rounded-lg shadow-2xs ${NODE_ICON_TONES[t]}`}
                            >
                              <Icon className="size-3.5" />
                            </span>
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
                title="撤销 (Ctrl+Z)"
                aria-label="撤销"
                className="shrink-0 rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35"
              >
                <Undo2 className="size-3.5" />
              </button>
              <button
                type="button"
                disabled={!redoStack.length}
                onClick={handleRedo}
                title="重做 (Ctrl+Y)"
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
          {isLoading || !activeDsl ? (
            <div className="grid h-full place-items-center text-xs text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
            </div>
          ) : (
            <WorkflowHighlightContext.Provider value={highlightSet}>
              <ReactFlow
                nodes={rfNodes}
                nodesDraggable={!readOnly}
                nodesConnectable={!readOnly}
                deleteKeyCode={null}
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
                onEdgeClick={(_, edge) => {
                  if (edge.data?.edgeKind === "loop_back" && typeof edge.data.edgeIndex === "number") {
                    handleEditLoopEdge(edge.data.edgeIndex);
                  }
                }}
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
              {activeTab === "state" && activeDsl && (
                <div className="space-y-4" data-testid="workflow-state-panel">
                  <p className="rounded-xl border border-border/70 bg-muted/30 px-2.5 py-2 text-[11px] leading-relaxed text-muted-foreground">
                    跨节点共享状态变量，各节点可通过{" "}
                    <code className="font-mono text-[10px]">{`{{state.字段名}}`}</code> 读写。
                  </p>
                  <div className="space-y-2">
                    {Object.entries(activeDsl.state_schema ?? {}).length === 0 ? (
                      <div className="rounded-xl border border-dashed border-border/80 px-3 py-4 text-center text-[11px] text-muted-foreground">
                        暂无共享状态字段
                      </div>
                    ) : (
                      Object.entries(activeDsl.state_schema ?? {}).map(([key, fspec]) => (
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
                          {!readOnly && dsl && (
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
                  {!readOnly && dsl && (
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

              {activeTab === "inspector" && selectedSpec && activeDsl && graph && (
                <WorkflowNodeInspector
                  session={session}
                  workflowId={workflowId}
                  dsl={activeDsl}
                  graph={graph}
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
                      <p className="py-6 text-center text-muted-foreground">暂无执行历史，点击右上角运行。</p>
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
                          const nodeSpec = activeDsl?.nodes.find((n) => n.id === nr.node_id);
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
                      const isViewing = selectedVersionId === ver.version_id;
                      return (
                        <div
                          key={ver.version_id}
                          className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2 ${
                            isViewing
                              ? "border-indigo-500/50 bg-indigo-500/5"
                              : isPublished
                                ? "border-emerald-500/40 bg-emerald-500/5"
                                : "border-border"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 font-medium text-foreground">
                              <span className="rounded-md border border-border/75 bg-foreground/[0.04] px-1.5 py-0.25 font-mono text-[10.5px] tabular-nums">
                                v{ver.version_num}
                              </span>
                              {ver.name?.trim() && (
                                <span className="truncate text-xs font-medium text-foreground">{ver.name.trim()}</span>
                              )}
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
                          <div className="flex shrink-0 items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleSelectVersion(isViewing ? null : ver.version_id)}
                              className="cursor-pointer rounded-lg border border-border px-2 py-1 text-[11px] font-medium text-foreground hover:bg-muted"
                            >
                              {isViewing ? "回草稿" : "查看"}
                            </button>
                            <button
                              type="button"
                              disabled={blocked || workflow.archived}
                              onClick={() => {
                                setActiveTab("runs");
                                void handleStartRun("manual", ver.version_id);
                              }}
                              className="cursor-pointer rounded-lg border border-border px-2 py-1 text-[11px] font-medium text-foreground hover:bg-muted disabled:opacity-40"
                            >
                              运行
                            </button>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              )}

              {activeTab === "schedules" && workflow && (
                <WorkflowSchedulePanel
                  session={session}
                  workflow={workflow}
                  disabled={busy !== null || dirty || saving || agentBusy || workflow.archived}
                  onStatus={setStatusMessage}
                  onBusy={setBusy}
                />
              )}
            </div>
          </section>
        )}
      </div>
    </aside>
  );
}
