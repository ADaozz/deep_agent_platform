"use client";

import { WorkflowSchedulePanel } from "./WorkflowSchedulePanel";
import { WorkflowApiIntegrationModal, WorkflowPublishConfirmModal } from "./WorkflowApiIntegrationModal";
import { WorkflowDebugDrawer } from "./WorkflowDebugDrawer";
import { WorkflowTopToolbar, type WorkflowTopToolbarProps } from "./WorkflowTopToolbar";
import {
  EnvVarEditorCard,
  EnvironmentVariablesPanel,
  SystemVariablesPanel,
} from "./WorkflowVariableDrawers";
import { WorkflowVersionSwitcher } from "./WorkflowVersionSwitcher";
import { workflowQueries, useTenantMembers, useWorkflowCatalog } from "./workflowQueries";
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
  Code2,
  History,
  Layers,
  LayoutGrid,
  Loader2,
  Maximize2,
  Minimize2,
  Play,
  Plus,
  Redo2,
  Map as MapIcon,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useModalHost } from "@/components/modal/ModalHost";
import { HttpCredentialWizardModal } from "@/features/capabilities/HttpCredentialWizardModal";
import { alignDrag, AlignmentGuides, type Guide } from "./WorkflowAlignment";
import { WorkflowCanvasBackground } from "./WorkflowCanvasBackground";
import { WorkflowExecutionTrace } from "./WorkflowExecutionTrace";
import { FitWorkflow, WorkflowOverview, type ViewportControlMode } from "./WorkflowViewport";
import { useWorkflowAutosave } from "./useWorkflowAutosave";
import { collectInputs } from "./WorkflowInputs";
import { WorkflowHighlightContext, WorkflowNodeCard, type FlowNodeData } from "./WorkflowNodeCard";
import { WORKFLOW_NODE_TOKENS } from "./nodes/workflowNodeTokens";
import { WorkflowNodeInspector, type WorkflowInspectorSectionTab } from "./WorkflowNodeInspector";
import { buildWorkflowValidationSummary } from "./workflowValidation";
import {
  addStep,
  availableStepPickerItems,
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
  patchWorkflowNode,
  connectSteps,
  fallbackPosition,
  NODE_ICON_TONES,
  nodeDisplayLabel,
  nodeLabels,
  removeEdge,
  variablesFor,
  type Branch,
  type NewNodeType,
  type StepLocation,
  type WorkflowHoverFocus,
} from "./workflowGraph";
import {
  type AuthSession,
  type HttpEntryKind,
  type WorkflowDSL,
  type WorkflowEnvVarSpec,
  type WorkflowNodeRunItem,
  type WorkflowNodeSpec,
  type WorkflowNodeType,
  type WorkflowRunItem,
  type WorkflowVersionItem,
  uploadLibraryFile,
  workflowsApi,
} from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { nodeSpecIcon } from "./WorkflowCard";
import {
  WorkflowLiveExecutionBanner,
  type WorkflowFailedRunSummary,
} from "./WorkflowLiveExecutionBanner";
import { WorkflowRuntimeInteractionPanel } from "./WorkflowRuntimeInteractionPanel";
import {
  extractRuntimeInteractions,
  parseInteractionFields,
  type RuntimeInteractionAttachment,
} from "./runtimeInteraction";
import {
  useWorkflowRunTracker,
  type WorkflowRunTrackerController,
} from "./useWorkflowRunTracker";
import type { WorkflowWorkspaceTab } from "@/lib/navigation";
import {
  deriveEdgeFlowState,
  isActiveWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";
import "@xyflow/react/dist/style.css";
import { runElkLayout } from "./workflowLayout";
import { WorkflowDataEdge, type FlowEdgeData } from "./WorkflowDataEdge";
import { NODE_MINIMAP_COLORS } from "./nodes/workflowNodeTokens";
import {
  toReferencedWorkflowNode,
  WorkflowNodeContextMenu,
  type ReferencedWorkflowNode,
  type WorkflowNodeContextMenuState,
} from "./WorkflowNodeContextMenu";

const nodeTypes = { workflowNode: WorkflowNodeCard };
const edgeTypes = { workflowEdge: WorkflowDataEdge };

export interface WorkflowDesignSessionState {
  workflowId: string;
  dsl: WorkflowDSL | null;
  undoStack: WorkflowDSL[];
  redoStack: WorkflowDSL[];
  dirty: boolean;
  selectedNodeId: string | null;
  viewport: { x: number; y: number; zoom: number } | null;
}

export interface WorkflowDebugHandoff {
  dslSnapshot: WorkflowDSL;
  targetNodeId?: string | null;
  autoRunSingleNode?: boolean;
  returnTab: "design";
}

interface CanvasProps {
  session: AuthSession;
  workflowId: string;
  initialRunId?: string | null;
  initialNodeId?: string | null;
  initialVersionId?: string | null;
  embedded?: boolean;
  /** Whether the workspace is currently in canvas focus mode (floating AI panel). */
  focusMode?: boolean;
  /** When set to "design", physically unmounts run tracker, banners, execution overlays, and runtime interaction panels. */
  workspaceTab?: "design" | "debug";
  /** Open the in-canvas debug drawer immediately on mount (e.g. legacy ?tab=debug deep link). */
  initialOpenDebug?: boolean;
  /** Open the shared state/variables drawer immediately on mount. */
  initialOpenVariables?: boolean;
  /** Open the environment variables drawer immediately on mount. */
  initialOpenEnv?: boolean;
  onConsumeInitialPanel?: () => void;
  designSession?: WorkflowDesignSessionState | null;
  onDesignSessionChange?: (next: WorkflowDesignSessionState) => void;
  onJumpToDebug?: (handoff: WorkflowDebugHandoff) => void;
  onOpenApiModal?: (version?: WorkflowVersionItem | null) => void;
  onOpenSettings?: () => void;
  onToggleArchive?: () => void;
  deleteAction?: WorkflowTopToolbarProps["deleteAction"];
  archiveBusy?: boolean;
  onOpenWorkspaceTab?: (tab: WorkflowWorkspaceTab, opts?: { runId?: string | null; versionId?: string | null }) => void;
  statusHost?: HTMLElement | null;
  actionHost?: HTMLElement | null;
  /** Horizontal pixel inset occupied by an expanded left floating panel over the canvas. */
  leftOverlayInset?: number;
  /** Horizontal pixel offset for top-left canvas controls so they clear both expanded panel and collapsed toggle. */
  topLeftInset?: number;
  /** Reports pixel height of any top notification banner stack above the canvas surface so left floating controls stay aligned with the canvas toolbar. */
  onTopBannerHeightChange?: (height: number) => void;
  onPendingChange?: (pending: boolean) => void;
  agentBusy?: boolean;
  onClose?: () => void;
  onWorkflowChanged?: () => void;
  onReferenceNode?: (node: ReferencedWorkflowNode) => void;
  onViewingVersionChange?: (version: WorkflowVersionItem | null) => void;
}

const EMPTY_NODE_RUN_MAP = new Map<string, WorkflowNodeRunItem>();
const NOOP_ASYNC = async () => undefined;
const NOOP = () => undefined;
const EMPTY_RUN_TRACKER: WorkflowRunTrackerController = {
  runs: [],
  resolvedRunId: null,
  runDetail: null,
  activeExecution: null,
  starting: false,
  nodeRunMap: EMPTY_NODE_RUN_MAP,
  effectiveRunStatus: undefined,
  liveProgress: null,
  refetchRuns: NOOP_ASYNC,
  refetchRunDetail: NOOP_ASYNC,
  beginManualStart: NOOP,
  commitStartedRun: NOOP,
  abortManualStart: NOOP,
  commitUpdatedRun: NOOP,
  pinHistoryRun: NOOP,
  followActiveRun: NOOP,
};

// A switch of tenant, principal, or workflow must not carry unsaved state to a different resource.
export function WorkflowCanvasDrawer(props: CanvasProps) {
  const { session, workflowId, workspaceTab } = props;
  const resetKey = `${session.tenantId}:${session.principalId}:${workflowId}`;
  if (workspaceTab === "design") {
    return <WorkflowCanvasCore key={`${resetKey}:design`} {...props} tracker={EMPTY_RUN_TRACKER} />;
  }
  return <WorkflowCanvasWithTracker key={resetKey} {...props} />;
}

function WorkflowCanvasWithTracker(props: CanvasProps) {
  const { session, workflowId, initialRunId = null, agentBusy = false } = props;
  const { data: workflow } = useQuery({
    ...workflowQueries(session, workflowId).detail,
    staleTime: 5_000,
  });
  const tracker = useWorkflowRunTracker({
    session,
    workflowId,
    initialRunId,
    activeDsl: workflow?.draft_dsl ?? null,
    agentBusy,
  });
  return <WorkflowCanvasCore {...props} tracker={tracker} />;
}

function computeDraftFingerprint(dsl: WorkflowDSL | null | undefined): string {
  if (!dsl) return "00000000";
  const canonical = JSON.stringify({
    inputs: dsl.inputs ?? {},
    state_schema: dsl.state_schema ?? {},
    nodes: (dsl.nodes ?? []).map((n) => {
      const rest = { ...n };
      delete rest.position;
      return rest;
    }),
    edges: dsl.edges ?? [],
  });
  let hash = 2166136261;
  for (let i = 0; i < canonical.length; i += 1) {
    hash ^= canonical.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

function WorkflowCanvasCore({
  session,
  workflowId,
  initialRunId = null,
  initialNodeId = null,
  initialVersionId = null,
  embedded = false,
  focusMode = false,
  workspaceTab,
  initialOpenDebug = false,
  initialOpenVariables = false,
  initialOpenEnv = false,
  onConsumeInitialPanel,
  designSession = null,
  onDesignSessionChange,
  onJumpToDebug,
  onOpenApiModal,
  onOpenSettings,
  onToggleArchive,
  deleteAction,
  archiveBusy = false,
  onOpenWorkspaceTab,
  statusHost,
  actionHost,
  leftOverlayInset = 0,
  topLeftInset = 0,
  onTopBannerHeightChange,
  onPendingChange,
  agentBusy = false,
  onClose,
  onWorkflowChanged,
  onReferenceNode,
  onViewingVersionChange,
  tracker,
}: CanvasProps & { tracker: WorkflowRunTrackerController }) {
  const isDesignTab = workspaceTab === "design";
  const restoredSession = designSession && designSession.workflowId === workflowId ? designSession : null;
  const { theme } = useTheme();
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const canvasContainerRef = useRef<HTMLDivElement | null>(null);
  const topBannerRef = useRef<HTMLDivElement | null>(null);
  const rightInspectorRef = useRef<HTMLElement | null>(null);
  const reactFlowRef = useRef<ReactFlowInstance<Node<FlowNodeData>, Edge<FlowEdgeData>> | null>(null);
  const [hoverFocus, setHoverFocus] = useState<WorkflowHoverFocus | null>(null);
  const [viewportMode, setViewportMode] = useState<ViewportControlMode>(
    restoredSession?.viewport ? "manual" : "fit",
  );
  const [focusSeq, setFocusSeq] = useState(0);
  const [rightOverlayInset, setRightOverlayInset] = useState(0);
  const [interactionOverlayWidth, setInteractionOverlayWidth] = useState(0);

  const [dsl, setDsl] = useState<WorkflowDSL | null>(() => restoredSession?.dsl ?? null);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(initialVersionId);
  const [undoStack, setUndoStack] = useState<WorkflowDSL[]>(() => restoredSession?.undoStack ?? []);
  const [redoStack, setRedoStack] = useState<WorkflowDSL[]>(() => restoredSession?.redoStack ?? []);
  const [dirty, setDirty] = useState<boolean>(() => restoredSession?.dirty ?? false);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => restoredSession?.selectedNodeId ?? null);
  const [activeTab, setActiveTab] = useState<
    "interaction" | "inspector" | "debug" | "state" | "env" | "runs" | "versions" | "schedules" | null
  >(
    isDesignTab
      ? initialOpenDebug
        ? "debug"
        : initialOpenVariables
          ? "state"
          : initialOpenEnv
            ? "env"
            : null
      : initialRunId
        ? "runs"
        : null,
  );
  // Explicit in-canvas debug session state (bound strictly to debugSessionId + draft fingerprint; zero historical leakage)
  const [debugPanelOpen, setDebugPanelOpen] = useState<boolean>(isDesignTab && initialOpenDebug);
  const [editingEnvVar, setEditingEnvVar] = useState<WorkflowEnvVarSpec | "new" | null>(null);
  useEffect(() => {
    if (activeTab !== "env") setEditingEnvVar(null);
  }, [activeTab]);
  useEffect(() => {
    if (!isDesignTab) return;
    if (initialOpenDebug) {
      setDebugPanelOpen(true);
      setActiveTab("debug");
      onConsumeInitialPanel?.();
    } else if (initialOpenVariables) {
      setActiveTab("state");
      onConsumeInitialPanel?.();
    } else if (initialOpenEnv) {
      setActiveTab("env");
      onConsumeInitialPanel?.();
    }
  }, [isDesignTab, initialOpenDebug, initialOpenVariables, initialOpenEnv, onConsumeInitialPanel]);
  const [debugSessionId, setDebugSessionId] = useState<string | null>(null);
  const [debugDraftFingerprint, setDebugDraftFingerprint] = useState<string | null>(null);
  const [debugRunDetail, setDebugRunDetail] = useState<WorkflowRunItem | null>(null);
  const [debugSingleNodeResult, setDebugSingleNodeResult] = useState<WorkflowNodeRunItem | null>(null);
  const [debugBusy, setDebugBusy] = useState<boolean>(false);
  const [debugError, setDebugError] = useState<string | null>(null);
  const [inspectorSectionReq, setInspectorSectionReq] = useState<{
    tab: WorkflowInspectorSectionTab;
    seq: number;
  } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  useEffect(() => {
    if (!statusMessage) return;
    const timer = setTimeout(() => setStatusMessage(null), 6000);
    return () => clearTimeout(timer);
  }, [statusMessage]);
  const [reviewComment, setReviewComment] = useState("");
  const [reviewFieldValues, setReviewFieldValues] = useState<Record<string, string>>({});
  const [reviewAttachments, setReviewAttachments] = useState<RuntimeInteractionAttachment[]>([]);
  const [uploadingReviewFile, setUploadingReviewFile] = useState(false);
  const [reviewValidationError, setReviewValidationError] = useState<string | null>(null);
  const [invalidReviewFieldKeys, setInvalidReviewFieldKeys] = useState<Set<string>>(() => new Set());
  const [reviewCommentInvalid, setReviewCommentInvalid] = useState(false);
  const [saveRecoveryToDraft, setSaveRecoveryToDraft] = useState(true);
  const dismissedInteractionKeysRef = useRef<Set<string>>(new Set());
  const lastAutoOpenedInteractionKeyRef = useRef<string | null>(null);
  const copiedNodeRef = useRef<WorkflowNodeSpec | null>(null);
  const pasteCountRef = useRef(0);
  const [stepPicker, setStepPicker] = useState<StepLocation | null>(null);
  const stepPickerFromHoverRef = useRef(false);
  const [pendingPlacement, setPendingPlacement] = useState<{
    type: NewNodeType;
    label: string;
    description: string;
    iconTone?: string;
    httpEntryKind?: HttpEntryKind;
    location?: StepLocation;
    initialPointer: { x: number; y: number };
  } | null>(null);
  const placementGhostRef = useRef<HTMLDivElement | null>(null);
  const pickerHoverCloseRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearPickerHoverTimer = useCallback(() => {
    if (pickerHoverCloseRef.current) {
      clearTimeout(pickerHoverCloseRef.current);
      pickerHoverCloseRef.current = null;
    }
  }, []);
  useEffect(() => () => clearPickerHoverTimer(), [clearPickerHoverTimer]);

  React.useLayoutEffect(() => {
    if (!pendingPlacement || !placementGhostRef.current) return;
    const { x, y } = pendingPlacement.initialPointer;
    placementGhostRef.current.style.transform = `translate3d(${x}px, ${y}px, 0)`;
  }, [pendingPlacement]);

  useEffect(() => {
    if (!pendingPlacement) return;
    const onPointerMove = (e: PointerEvent) => {
      if (placementGhostRef.current) {
        placementGhostRef.current.style.transform = `translate3d(${e.clientX}px, ${e.clientY}px, 0)`;
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setPendingPlacement(null);
      }
    };
    const onContextMenu = (e: MouseEvent) => {
      e.preventDefault();
      setPendingPlacement(null);
    };
    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0) {
        setPendingPlacement(null);
        return;
      }
      const target = e.target as globalThis.Node | null;
      if (canvasContainerRef.current?.contains(target)) return;
      setPendingPlacement(null);
    };
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("contextmenu", onContextMenu, true);
    document.addEventListener("pointerdown", onPointerDown, true);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("contextmenu", onContextMenu, true);
      document.removeEventListener("pointerdown", onPointerDown, true);
    };
  }, [pendingPlacement]);
  const [mapOverride, setMapOverride] = useState<boolean | null>(null);
  const [layoutRevision, setLayoutRevision] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [contextMenu, setContextMenu] = useState<WorkflowNodeContextMenuState | null>(null);
  const [singleNodeRuns, setSingleNodeRuns] = useState<Record<string, WorkflowNodeRunItem>>({});
  const [runningSingleNodeId, setRunningSingleNodeId] = useState<string | null>(null);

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
  const layoutSeededRef = useRef<string | null>(
    restoredSession?.dsl && restoredSession.dirty ? `${workflowId}:restored` : null,
  );

  const { data: workflow, isLoading } = useQuery({
    ...workflowQueries(session, workflowId).detail,
    staleTime: 5_000,
  });

  const versions = useMemo(() => workflow?.versions ?? [], [workflow?.versions]);
  const viewingVersion = useMemo(
    () => (selectedVersionId ? (versions.find((v) => v.version_id === selectedVersionId) ?? null) : null),
    [selectedVersionId, versions],
  );
  const isViewingVersion = Boolean(viewingVersion);
  const canEditWorkflow = workflow?.can_edit !== false;
  const activeDsl = viewingVersion ? viewingVersion.dsl : dsl;

  useEffect(() => {
    onViewingVersionChange?.(viewingVersion);
    return () => {
      onViewingVersionChange?.(null);
    };
  }, [onViewingVersionChange, viewingVersion]);

  const {
    runs,
    resolvedRunId,
    runDetail,
    activeExecution,
    starting: startingRun,
    nodeRunMap,
    effectiveRunStatus,
    liveProgress,
    refetchRuns,
    refetchRunDetail,
    beginManualStart,
    commitStartedRun,
    abortManualStart,
    commitUpdatedRun,
    pinHistoryRun,
    followActiveRun,
  } = isDesignTab ? EMPTY_RUN_TRACKER : tracker;

  const draftFingerprint = useMemo(() => computeDraftFingerprint(activeDsl), [activeDsl]);
  const isDebugOverlayActive = Boolean(
    isDesignTab &&
      debugPanelOpen &&
      debugSessionId &&
      debugDraftFingerprint &&
      debugDraftFingerprint === draftFingerprint,
  );
  const debugNodeRunMap = useMemo(() => {
    if (!isDebugOverlayActive) return EMPTY_NODE_RUN_MAP;
    const map = new Map<string, WorkflowNodeRunItem>();
    if (debugSingleNodeResult) {
      map.set(debugSingleNodeResult.node_id, debugSingleNodeResult);
      return map;
    }
    for (const nr of debugRunDetail?.nodes ?? []) {
      map.set(nr.node_id, nr);
    }
    return map;
  }, [isDebugOverlayActive, debugSingleNodeResult, debugRunDetail?.nodes]);

  // Poll active in-canvas debug run ONLY while debug panel is open and the run is still active
  const activeDebugRunId =
    isDesignTab && debugPanelOpen && debugRunDetail && isActiveWorkflowRunStatus(debugRunDetail.status)
      ? debugRunDetail.workflow_run_id
      : null;
  useEffect(() => {
    if (!activeDebugRunId) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const ctrl = new AbortController();
    const poll = async () => {
      try {
        const latest = await workflowsApi(session).getRun(activeDebugRunId, ctrl.signal);
        if (disposed || ctrl.signal.aborted) return;
        setDebugRunDetail((cur) => (cur?.workflow_run_id === latest.workflow_run_id ? latest : cur));
        if (isActiveWorkflowRunStatus(latest.status)) {
          timer = setTimeout(() => void poll(), 1500);
        }
      } catch {
        if (!disposed && !ctrl.signal.aborted) {
          timer = setTimeout(() => void poll(), 2500);
        }
      }
    };
    timer = setTimeout(() => void poll(), 1200);
    return () => {
      disposed = true;
      ctrl.abort();
      if (timer) clearTimeout(timer);
    };
  }, [activeDebugRunId, session]);

  const effectiveNodeRunMap = useMemo(() => {
    if (isDesignTab) return debugNodeRunMap;
    const keys = Object.keys(singleNodeRuns);
    if (keys.length === 0) return nodeRunMap;
    const merged = new Map(nodeRunMap);
    for (const [nid, nr] of Object.entries(singleNodeRuns)) {
      merged.set(nid, nr);
    }
    return merged;
  }, [isDesignTab, debugNodeRunMap, nodeRunMap, singleNodeRuns]);

  const closeDebugPanel = useCallback(() => {
    setDebugPanelOpen(false);
    setDebugSessionId(null);
    setDebugDraftFingerprint(null);
    setDebugRunDetail(null);
    setDebugSingleNodeResult(null);
    setDebugError(null);
    setActiveTab((cur) => (cur === "debug" ? null : cur));
  }, []);

  const clearDebugSession = useCallback(() => {
    setDebugSessionId(null);
    setDebugDraftFingerprint(null);
    setDebugRunDetail(null);
    setDebugSingleNodeResult(null);
    setDebugError(null);
  }, []);

  const openDebugPanel = useCallback(() => {
    setStepPicker(null);
    setHoverFocus(null);
    setDebugPanelOpen(true);
    setActiveTab("debug");
  }, []);

  const handleStartInCanvasDebugRun = useCallback(
    async ({
      inputs,
      approvalStrategy,
      mockSideEffects,
    }: {
      inputs: Record<string, unknown>;
      approvalStrategy: "pause" | "auto_approve" | "auto_reject";
      mockSideEffects: boolean;
    }) => {
      if (!activeDsl) return;
      const fp = computeDraftFingerprint(activeDsl);
      setDebugBusy(true);
      setDebugError(null);
      setDebugSingleNodeResult(null);
      try {
        const started = await workflowsApi(session).startRun(workflowId, {
          trigger_type: "test",
          environment: "debug",
          version_id: null,
          inputs,
          dsl_override: activeDsl,
          debug_review_mode: approvalStrategy,
          execute_inline: true,
        });
        setDebugSessionId(started.workflow_run_id);
        setDebugDraftFingerprint(fp);
        setDebugRunDetail(started);
        const firstInteresting =
          (started.nodes ?? []).find((n) => n.status === "WAITING_APPROVAL" || n.status === "FAILED") ??
          (started.nodes ?? [])[(started.nodes ?? []).length - 1];
        if (firstInteresting) setSelectedNodeId(firstInteresting.node_id);
      } catch (err) {
        setDebugError(err instanceof Error ? err.message : "启动试运行失败");
      } finally {
        setDebugBusy(false);
      }
    },
    [activeDsl, session, workflowId],
  );

  const handleRunInCanvasSingleNode = useCallback(
    async (nodeId: string, inputs: Record<string, unknown>) => {
      if (!activeDsl) return;
      const spec = activeDsl.nodes.find((n) => n.id === nodeId);
      if (!spec) return;
      if (spec.type === "http_request") {
        setDebugError("数据接口请求与网页采集节点当前已禁用");
        return;
      }
      const fp = computeDraftFingerprint(activeDsl);
      const label = spec.title?.trim() || nodeDisplayLabel(spec);
      const startedAt = new Date().toISOString();
      const ephemeralId = `single:${spec.id}:${Date.now()}`;
      setDebugPanelOpen(true);
      setActiveTab("debug");
      setSelectedNodeId(spec.id);
      setDebugBusy(true);
      setDebugError(null);
      setDebugRunDetail(null);
      setDebugSessionId(ephemeralId);
      setDebugDraftFingerprint(fp);
      setRunningSingleNodeId(spec.id);
      setDebugSingleNodeResult({
        node_run_id: `single_pending_${spec.id}`,
        workflow_run_id: ephemeralId,
        node_id: spec.id,
        node_type: spec.type,
        attempt: 1,
        status: "RUNNING",
        inputs,
        output_text: "",
        output_data: {},
        artifact_ids: [],
        agent_run_id: null,
        runtime_thread_id: null,
        pending_interaction: null,
        error_message: null,
        side_effect_committed: false,
        started_at: startedAt,
        completed_at: null,
        metrics: null,
        logs: [{ ts: startedAt, level: "info", message: `开始单独运行节点「${label}」…` }],
      });
      try {
        const result = await workflowsApi(session).runNode(workflowId, spec.id, {
          dsl: activeDsl,
          inputs,
          source_run_id: debugRunDetail?.workflow_run_id ?? null,
        });
        setDebugSingleNodeResult(result);
      } catch (err) {
        const errMsg = err instanceof Error ? err.message : "单独运行节点失败";
        const endedAt = new Date().toISOString();
        setDebugError(errMsg);
        setDebugSingleNodeResult({
          node_run_id: `single_err_${spec.id}`,
          workflow_run_id: ephemeralId,
          node_id: spec.id,
          node_type: spec.type,
          attempt: 1,
          status: "FAILED",
          inputs,
          output_text: "",
          output_data: {},
          artifact_ids: [],
          agent_run_id: null,
          runtime_thread_id: null,
          pending_interaction: null,
          error_message: errMsg,
          side_effect_committed: false,
          started_at: startedAt,
          completed_at: endedAt,
          metrics: { duration_ms: Math.max(0, Date.now() - Date.parse(startedAt)) },
          logs: [
            { ts: startedAt, level: "info", message: `开始单独运行节点「${label}」` },
            { ts: endedAt, level: "error", message: "单独运行失败", detail: errMsg },
          ],
        });
      } finally {
        setDebugBusy(false);
        setRunningSingleNodeId(null);
      }
    },
    [activeDsl, debugRunDetail?.workflow_run_id, session, workflowId],
  );

  const handleSelectHistoryDebugRun = useCallback(
    async (runId: string) => {
      setDebugBusy(true);
      setDebugError(null);
      setDebugSingleNodeResult(null);
      try {
        const detail = await workflowsApi(session).getRun(runId);
        setDebugSessionId(detail.workflow_run_id);
        setDebugDraftFingerprint(draftFingerprint);
        setDebugRunDetail(detail);
        const firstNode = (detail.nodes ?? [])[(detail.nodes ?? []).length - 1];
        if (firstNode) setSelectedNodeId(firstNode.node_id);
      } catch (err) {
        setDebugError(err instanceof Error ? err.message : "加载调试记录失败");
      } finally {
        setDebugBusy(false);
      }
    },
    [draftFingerprint, session],
  );

  const handleRespondInCanvasDebugReview = useCallback(
    async (nodeId: string, action: "approve" | "reject", comment: string) => {
      if (!debugRunDetail) return;
      setDebugError(null);
      try {
        const updated = await workflowsApi(session).respondReview(debugRunDetail.workflow_run_id, nodeId, {
          approved: action === "approve",
          action,
          expected_revision: debugRunDetail.revision,
          comment: comment.trim() || (action === "approve" ? "调试模拟通过" : "调试模拟驳回"),
        });
        setDebugRunDetail(updated);
      } catch (err) {
        setDebugError(err instanceof Error ? err.message : "提交模拟审批失败");
      }
    },
    [debugRunDetail, session],
  );

  const handleCancelInCanvasDebugRun = useCallback(async () => {
    if (!debugRunDetail) return;
    setDebugError(null);
    try {
      const updated = await workflowsApi(session).cancelRun(debugRunDetail.workflow_run_id);
      setDebugRunDetail(updated);
    } catch (err) {
      setDebugError(err instanceof Error ? err.message : "停止试运行失败");
    }
  }, [debugRunDetail, session]);

  const savedViewportRef = useRef<{ x: number; y: number; zoom: number } | null>(
    restoredSession?.viewport ?? null,
  );
  const persistDesignSession = useCallback(
    (override?: Partial<WorkflowDesignSessionState>) => {
      if (!isDesignTab || !onDesignSessionChange) return;
      const vp = reactFlowRef.current ? reactFlowRef.current.getViewport() : savedViewportRef.current;
      savedViewportRef.current = vp;
      onDesignSessionChange({
        workflowId,
        dsl: override?.dsl !== undefined ? override.dsl : latestDsl.current,
        undoStack: override?.undoStack ?? undoStack,
        redoStack: override?.redoStack ?? redoStack,
        dirty: override?.dirty ?? dirty,
        selectedNodeId: override?.selectedNodeId !== undefined ? override.selectedNodeId : selectedNodeId,
        viewport: override?.viewport !== undefined ? override.viewport : vp,
      });
    },
    [isDesignTab, onDesignSessionChange, workflowId, undoStack, redoStack, dirty, selectedNodeId],
  );
  useEffect(() => {
    if (!isDesignTab || !onDesignSessionChange || !dsl) return;
    persistDesignSession();
  }, [isDesignTab, onDesignSessionChange, dsl, undoStack, redoStack, dirty, selectedNodeId, persistDesignSession]);

  const hasLlmNodes = Boolean(activeDsl?.nodes.some((n) => n.type === "llm"));
  const hasKnowledgeNodes = Boolean(activeDsl?.nodes.some((n) => n.type === "knowledge"));
  const hasHumanReviewNodes = Boolean(activeDsl?.nodes.some((n) => n.type === "human_review"));

  const { models: catalogModels, knowledgeSpaces: catalogSpaces } = useWorkflowCatalog(
    session, hasLlmNodes, hasKnowledgeNodes,
  );
  const { data: tenantMembers } = useTenantMembers(session, hasHumanReviewNodes);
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

  const memberNameMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const m of tenantMembers ?? []) {
      map[m.principal_id] = m.display_name?.trim() || m.email?.trim() || m.principal_id;
    }
    return map;
  }, [tenantMembers]);

  const graph = useMemo(() => (activeDsl ? buildWorkflowGraph(activeDsl) : null), [activeDsl]);
  const edgePathRoles = useMemo(
    () => (activeDsl && graph ? computeEdgePathRoles(activeDsl, graph) : new Map()),
    [activeDsl, graph],
  );
  const highlightSet = useMemo(
    () => (activeDsl && graph ? computeHoverHighlight(activeDsl, hoverFocus, graph) : null),
    [activeDsl, hoverFocus, graph],
  );

  const activeTabRef = useRef(activeTab);
  React.useLayoutEffect(() => {
    activeTabRef.current = activeTab;
  }, [activeTab]);
  const inspectorTabRef = useRef<WorkflowInspectorSectionTab>("basic");
  const handleInspectorTabChange = useCallback((tab: WorkflowInspectorSectionTab) => {
    inspectorTabRef.current = tab;
  }, []);

  const runtimeInteractions = useMemo(
    () => (isDesignTab ? [] : extractRuntimeInteractions(runDetail, activeDsl)),
    [isDesignTab, runDetail, activeDsl],
  );
  const waitingInteractions = useMemo(
    () => runtimeInteractions.filter((item) => item.severity === "waiting"),
    [runtimeInteractions],
  );
  const [selectedInteractionNodeId, setSelectedInteractionNodeId] = useState<string | null>(null);
  const activeInteraction = useMemo(
    () =>
      isDesignTab
        ? null
        : (runtimeInteractions.find((item) => item.nodeId === selectedInteractionNodeId) ??
          runtimeInteractions[0] ??
          null),
    [isDesignTab, runtimeInteractions, selectedInteractionNodeId],
  );
  const activeInteractionKey = activeInteraction?.key ?? null;

  const failedRunSummary = useMemo<WorkflowFailedRunSummary | null>(() => {
    if (isDesignTab || liveProgress || runDetail?.status !== "FAILED") return null;
    const failedNode = (runDetail.nodes ?? []).find((n) => n.status === "FAILED") ?? null;
    const failedTitle =
      (failedNode && activeDsl?.nodes.find((n) => n.id === failedNode.node_id)?.title?.trim()) ||
      failedNode?.node_id ||
      "工作流执行";
    return {
      nodeId: failedNode?.node_id ?? null,
      title: failedTitle,
      message: failedNode?.error_message || runDetail.error_message || "节点执行失败",
      runShortLabel: runDetail.workflow_run_id ? `#${runDetail.workflow_run_id.slice(-6)}` : null,
    };
  }, [liveProgress, runDetail, activeDsl]);

  const handleOpenRuntimeInteraction = useCallback((nodeId?: string) => {
    const target =
      (nodeId ? runtimeInteractions.find((item) => item.nodeId === nodeId) : null) ??
      activeInteraction ??
      runtimeInteractions[0] ??
      null;
    if (!target) return;
    dismissedInteractionKeysRef.current.delete(target.key);
    setSelectedInteractionNodeId(target.nodeId);
    setStepPicker(null);
    setHoverFocus(null);
    // Open interaction panel purely as an overlay without altering canvas viewport/zoom/node coordinates.
    setActiveTab("interaction");
  }, [runtimeInteractions, activeInteraction]);

  const handleCloseRuntimeInteraction = useCallback(() => {
    if (activeInteraction) {
      dismissedInteractionKeysRef.current.add(activeInteraction.key);
    }
    for (const item of waitingInteractions) {
      dismissedInteractionKeysRef.current.add(item.key);
    }
    setActiveTab(null);
  }, [activeInteraction, waitingInteractions]);

  const handleToggleRuntimeInteraction = useCallback(() => {
    if (activeTabRef.current === "interaction") {
      handleCloseRuntimeInteraction();
    } else {
      handleOpenRuntimeInteraction();
    }
  }, [handleCloseRuntimeInteraction, handleOpenRuntimeInteraction]);

  // Auto-open the unified Runtime Interaction Panel when a new blocking waiting interaction arrives
  // without changing canvas viewport, zoom, or node coordinates.
  useEffect(() => {
    if (isDesignTab) return;
    const firstAutoOpen = runtimeInteractions.find((item) => item.autoOpen) ?? null;
    if (!firstAutoOpen) {
      lastAutoOpenedInteractionKeyRef.current = null;
      return;
    }
    if (
      dismissedInteractionKeysRef.current.has(firstAutoOpen.key) ||
      lastAutoOpenedInteractionKeyRef.current === firstAutoOpen.key
    ) {
      return;
    }
    lastAutoOpenedInteractionKeyRef.current = firstAutoOpen.key;
    setSelectedInteractionNodeId(firstAutoOpen.nodeId);
    setActiveTab("interaction");
  }, [runtimeInteractions]);

  // Close the runtime interaction context cleanly once all interactions resolve.
  useEffect(() => {
    if (activeTab === "interaction" && !activeInteraction) {
      setActiveTab(null);
    }
  }, [activeTab, activeInteraction]);

  // Reset per-interaction form state whenever the active interaction changes.
  useEffect(() => {
    setReviewComment("");
    setReviewFieldValues({});
    setReviewAttachments([]);
    setReviewValidationError(null);
    setInvalidReviewFieldKeys(new Set());
    setReviewCommentInvalid(false);
  }, [activeInteractionKey]);

  const handleFocusNode = useCallback(
    (nodeId: string, openTab?: WorkflowInspectorSectionTab) => {
      setStepPicker(null);
      setHoverFocus(null);
      setSelectedNodeId(nodeId);
      const targetTab: WorkflowInspectorSectionTab =
        openTab ??
        (activeTabRef.current === "inspector" && inspectorTabRef.current === "execution" && resolvedRunId
          ? "execution"
          : "basic");
      inspectorTabRef.current = targetTab;
      setActiveTab("inspector");
      setInspectorSectionReq((prev) => ({ tab: targetTab, seq: (prev?.seq ?? 0) + 1 }));
      setViewportMode("focus");
      setFocusSeq((s) => s + 1);
    },
    [resolvedRunId],
  );

  const handleCanvasNodeClick = useCallback(
    (nodeId: string) => {
      if (isDesignTab && activeTabRef.current === "debug") {
        setStepPicker(null);
        setHoverFocus(null);
        setSelectedNodeId(nodeId);
        return;
      }
      const waitingMatch = waitingInteractions.find((item) => item.nodeId === nodeId);
      if (waitingMatch) {
        handleOpenRuntimeInteraction(waitingMatch.nodeId);
        return;
      }
      handleFocusNode(nodeId);
    },
    [isDesignTab, waitingInteractions, handleOpenRuntimeInteraction, handleFocusNode],
  );

  const handleLocateNode = useCallback((nodeId: string) => {
    setStepPicker(null);
    setHoverFocus(null);
    setSelectedNodeId(nodeId);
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
    if (!isDesignTab && initialRunId) {
      setActiveTab("runs");
    }
    if (initialNodeId) {
      setSelectedNodeId(initialNodeId);
      setViewportMode("focus");
      setFocusSeq((s) => s + 1);
    }
  }, [isDesignTab, initialRunId, initialNodeId]);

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
      if (!dsl || readOnly) return;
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
      setSingleNodeRuns((prev) => {
        if (!(nodeId in prev)) return prev;
        const next = { ...prev };
        delete next[nodeId];
        return next;
      });
    },
    [commitDsl, dsl],
  );

  const handleDuplicateNode = useCallback(
    (spec: WorkflowNodeSpec) => {
      if (!dsl || agentBusy || workflow?.archived || isViewingVersion) return;
      if (spec.type === "input") {
        setStatusMessage("输入节点不可复制");
        return;
      }
      const res = cloneNodeSpec(dsl, spec, { x: 48, y: 48 });
      if (!res) {
        setStatusMessage("无法复制该节点");
        return;
      }
      commitDsl(res.dsl);
      setSelectedNodeId(res.clonedId);
      inspectorTabRef.current = "basic";
      setActiveTab("inspector");
      setInspectorSectionReq((prev) => ({ tab: "basic", seq: (prev?.seq ?? 0) + 1 }));
      setStatusMessage(`已复制节点「${spec.title?.trim() || nodeDisplayLabel(spec)}」`);
    },
    [agentBusy, commitDsl, dsl, isViewingVersion, workflow?.archived],
  );

  const handleRequestDeleteNode = useCallback(
    async (spec: WorkflowNodeSpec) => {
      if (!dsl || agentBusy || workflow?.archived || isViewingVersion) return;
      if (!canDeleteNode(dsl, spec.id)) {
        setStatusMessage("输入节点为工作流起点，不可删除");
        return;
      }
      const label = spec.title?.trim() || nodeDisplayLabel(spec);
      const edgeCount = dsl.edges.filter((e) => e.source === spec.id || e.target === spec.id).length;
      const confirmed = await modal.confirm({
        title: `确认删除节点「${label}」？`,
        description:
          edgeCount > 0
            ? `删除该节点将同时移除与其相连的 ${edgeCount} 条连线，确认继续吗？`
            : "删除后将从当前工作流草稿中移除该节点，确认继续吗？",
        action: "确认删除",
        destructive: true,
      });
      if (!confirmed) return;
      handleDeleteNode(spec.id);
      setStatusMessage(`已删除节点「${label}」`);
    },
    [agentBusy, dsl, handleDeleteNode, isViewingVersion, modal, workflow?.archived],
  );

  const handleRunSingleNode = useCallback(
    async (spec: WorkflowNodeSpec) => {
      if (!activeDsl || runningSingleNodeId) return;
      if (spec.type === "http_request") {
        setStatusMessage("数据接口请求与网页采集节点当前已禁用");
        return;
      }
      if (isDesignTab) {
        void handleRunInCanvasSingleNode(spec.id, {});
        return;
      }
      const label = spec.title?.trim() || nodeDisplayLabel(spec);
      const startedAt = new Date().toISOString();
      setSelectedNodeId(spec.id);
      inspectorTabRef.current = "execution";
      setActiveTab("inspector");
      setInspectorSectionReq((prev) => ({ tab: "execution", seq: (prev?.seq ?? 0) + 1 }));
      setRunningSingleNodeId(spec.id);
      setStatusMessage(`正在单独运行节点「${label}」…`);
      setSingleNodeRuns((prev) => ({
        ...prev,
        [spec.id]: {
          node_run_id: `single_pending_${spec.id}`,
          workflow_run_id: "single_node_test",
          node_id: spec.id,
          node_type: spec.type,
          attempt: 1,
          status: "RUNNING",
          inputs: {},
          output_text: "",
          output_data: {},
          artifact_ids: [],
          agent_run_id: null,
          runtime_thread_id: null,
          pending_interaction: null,
          error_message: null,
          side_effect_committed: false,
          started_at: startedAt,
          completed_at: null,
          metrics: null,
          logs: [{ ts: startedAt, level: "info", message: `开始单独运行节点「${label}」…` }],
        },
      }));
      try {
        const result = await workflowsApi(session).runNode(workflowId, spec.id, {
          dsl: activeDsl,
          source_run_id: resolvedRunId,
        });
        setSingleNodeRuns((prev) => ({ ...prev, [spec.id]: result }));
        setStatusMessage(
          result.status === "COMPLETED"
            ? `节点「${label}」单独运行完成`
            : result.status === "FAILED"
              ? `节点「${label}」运行失败：${result.error_message || "请查看执行详情"}`
              : `节点「${label}」单步运行状态：${workflowStatusMeta(result.status).label}`,
        );
      } catch (err) {
        const errMsg = err instanceof Error ? err.message : "单独运行节点失败";
        const endedAt = new Date().toISOString();
        setSingleNodeRuns((prev) => ({
          ...prev,
          [spec.id]: {
            node_run_id: `single_err_${spec.id}`,
            workflow_run_id: "single_node_test",
            node_id: spec.id,
            node_type: spec.type,
            attempt: 1,
            status: "FAILED",
            inputs: {},
            output_text: "",
            output_data: {},
            artifact_ids: [],
            agent_run_id: null,
            runtime_thread_id: null,
            pending_interaction: null,
            error_message: errMsg,
            side_effect_committed: false,
            started_at: startedAt,
            completed_at: endedAt,
            metrics: { duration_ms: Math.max(0, Date.now() - Date.parse(startedAt)) },
            logs: [
              { ts: startedAt, level: "info", message: `开始单独运行节点「${label}」` },
              { ts: endedAt, level: "error", message: "单独运行失败", detail: errMsg },
            ],
          },
        }));
        setStatusMessage(`节点「${label}」运行失败：${errMsg}`);
      } finally {
        setRunningSingleNodeId(null);
      }
    },
    [activeDsl, handleRunInCanvasSingleNode, isDesignTab, resolvedRunId, runningSingleNodeId, session, workflowId],
  );

  const handleEditLoopEdge = useCallback(
    (edgeIndex: number) => {
      const current = latestDsl.current;
      const edge = current?.edges[edgeIndex];
      if (!edge) return;
      setStepPicker(null);
      setHoverFocus(null);
      setSelectedNodeId(edge.source);
      inspectorTabRef.current = "advanced";
      setActiveTab("inspector");
      setInspectorSectionReq((prev) => ({ tab: "advanced", seq: (prev?.seq ?? 0) + 1 }));
      setViewportMode("focus");
      setFocusSeq((s) => s + 1);
    },
    [],
  );

  // Generate display coordinates only. Opening an unpositioned branch must not write a draft.
  const graphKey = useMemo(
    () => JSON.stringify([activeDsl?.nodes.map((node) => node.id), activeDsl?.edges]),
    [activeDsl],
  );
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

  const readOnly = agentBusy || !!workflow?.archived || !canEditWorkflow || isViewingVersion;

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

  const loopCounts = useMemo<Record<string, number>>(() => {
    const raw = (isDebugOverlayActive ? debugRunDetail?.outputs : runDetail?.outputs)?._loop_counts;
    if (!raw || typeof raw !== "object") return {};
    const result: Record<string, number> = {};
    for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
      const num = typeof value === "number" ? value : Number(value);
      if (Number.isFinite(num) && num >= 0) result[key] = num;
    }
    return result;
  }, [isDebugOverlayActive, debugRunDetail?.outputs, runDetail?.outputs]);

  // Build React Flow nodes & edges whenever active DSL or run overlay updates.
  // Preserve existing React Flow node internals (measured, dragging) so updates NEVER flash/re-measure.
  useEffect(() => {
    if (!activeDsl || !graph) return;
    const showOverlay = !isDesignTab || isDebugOverlayActive;
    const overlayRunStatus = isDesignTab
      ? (debugSingleNodeResult?.status ?? debugRunDetail?.status)
      : effectiveRunStatus;
    const overlayRunId = isDesignTab ? debugSessionId : resolvedRunId;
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
          selected:
            (spec.id === selectedNodeId && (activeTab === "inspector" || activeTab === "debug")) ||
            (spec.id === activeInteraction?.nodeId && activeTab === "interaction"),
          deletable: false,
          position,
          data: {
            spec,
            dsl: activeDsl,
            graph,
            nodeRun: showOverlay ? effectiveNodeRunMap.get(spec.id) : undefined,
            runStatus: showOverlay ? overlayRunStatus : undefined,
            runLabel: showOverlay && overlayRunId ? `#${overlayRunId.slice(-6)}` : undefined,
            issues: validationSummary.byNode.get(spec.id),
            readOnly,
            modelNameMap,
            spaceNameMap,
            memberNameMap,
            onQuickAdd: handleQuickAdd,
            onFocusNode: handleFocusNode,
            onHoverFocus: setHoverFocus,
          },
        };
      });
    });

    const nodeById = graph.byId;
    let loopLaneCursor = 0;
    const nextEdges: Edge<FlowEdgeData>[] = activeDsl.edges.map((e, idx) => {
      const srcNode = nodeById.get(e.source);
      const srcRun = effectiveNodeRunMap.get(e.source);
      const tgtRun = effectiveNodeRunMap.get(e.target);
      const isLoopBack = e.edge_kind === "loop_back";
      const branch =
        srcNode?.type === "condition"
          ? (branchOf(e.condition_label) ?? conditionBranchesOf(srcNode)[0]?.id ?? "true")
          : srcNode?.type === "human_review"
            ? (branchOf(e.condition_label) ?? "approved")
            : undefined;
      let branchMatched: boolean | undefined;
      if ((srcNode?.type === "condition" || srcNode?.type === "human_review") && srcRun?.status === "COMPLETED" && branch) {
        const rawMatched =
          (typeof srcRun.output_data?.branch === "string" && srcRun.output_data.branch) ||
          (typeof srcRun.output_data?.matched_case === "string" && srcRun.output_data.matched_case) ||
          (srcNode.type === "human_review" && typeof srcRun.output_data?.decision === "string"
            ? srcRun.output_data.decision === "rejected"
              ? "rejected"
              : "approved"
            : undefined) ||
          (typeof srcRun.output_data?.matched === "boolean"
            ? srcRun.output_data.matched
              ? "true"
              : "false"
            : undefined);
        const matchedBranch = branchOf(rawMatched);
        if (matchedBranch) {
          branchMatched = matchedBranch === branch;
        }
      }
      const loopLane = isLoopBack ? loopLaneCursor++ : 0;
      const loopCount = showOverlay && isLoopBack ? loopCounts[`${e.source}->${e.target}`] : undefined;
      const flowState: FlowEdgeData["flowState"] = !showOverlay
        ? "idle"
        : deriveEdgeFlowState(
            srcRun?.status,
            tgtRun?.status,
            isLoopBack,
            { branchMatched },
          );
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
          loopLane,
          loopCount,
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
    activeInteraction?.nodeId,
    effectiveNodeRunMap,
    isDesignTab,
    isDebugOverlayActive,
    debugRunDetail?.status,
    debugSingleNodeResult?.status,
    debugSessionId,
    loopCounts,
    effectiveRunStatus,
    resolvedRunId,
    validationSummary,
    readOnly,
    modelNameMap,
    spaceNameMap,
    memberNameMap,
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
      if (src?.type === "condition") {
        if (conn.sourceHandle) return conn.sourceHandle;
        return conditionBranchesOf(src)[0]?.id ?? "true";
      }
      if (src?.type === "human_review") {
        if (conn.sourceHandle) return conn.sourceHandle;
        return "approved";
      }
      return undefined;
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
      if (!dsl || readOnly || deletedEdges.length === 0) return;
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
    if (readOnly) {
      const safeChanges = changes.filter((c) => c.type !== "position" && c.type !== "remove");
      if (safeChanges.length) onRfNodesChange(safeChanges);
      return;
    }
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

  const handleAddNode = (type: NewNodeType, location?: StepLocation, httpEntryKind?: HttpEntryKind) => {
    if (!dsl || readOnly) return;
    if ((type as string) === "http_request") return;
    const loc = location ?? stepPicker ?? (selectedNodeId ? { source: selectedNodeId } : {});
    setStepPicker(null);
    const idPrefix = type === "http_request" ? (httpEntryKind === "web_collect" ? "web" : "http") : type;
    const id = `${idPrefix}_${Math.random().toString(36).slice(2, 6)}`;
    const next = addStep(dsl, { ...loc, type, id, httpEntryKind });
    if (next === dsl) return;
    commitDsl(next);
    setSelectedNodeId(id);
    inspectorTabRef.current = "basic";
    setActiveTab("inspector");
    setInspectorSectionReq((prev) => ({ tab: "basic", seq: (prev?.seq ?? 0) + 1 }));
  };

  const {
    saving,
    error: saveError,
    flush,
  } = useWorkflowAutosave(
    dirty ? dsl : null,
    async (snapshot) => {
      const key = workflowQueries(session, workflowId).detail.queryKey;
      const updated = await workflowsApi(session).updateDraft(workflowId, snapshot);
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData(key, { ...workflow, ...updated });
      if (latestDsl.current === snapshot) {
        setDirty(false);
        void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
        void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
      }
    },
    { flushOnUnmount: !isDesignTab },
  );
  useEffect(() => {
    onPendingChange?.(dirty || saving);
  }, [dirty, saving, onPendingChange]);

  const handleOpenVersionApi = (ver: WorkflowVersionItem, justPublished = false) => {
    if (isDesignTab && onOpenApiModal) {
      persistDesignSession();
      onOpenApiModal(ver);
      return;
    }
    void modal.open(
      WorkflowApiIntegrationModal,
      {
        session,
        workflowId,
        version: ver,
        canManageKeys: !workflow?.archived,
        justPublished,
      },
      { wide: true },
    );
  };

  const handlePublish = async () => {
    if (isViewingVersion || !dsl) return;
    const confirmed = await modal.open(WorkflowPublishConfirmModal, {
      dsl,
      nextVersionNum: (workflow?.latest_version_num ?? 0) + 1,
    });
    if (!confirmed) return;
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
      const ver = await workflowsApi(session).publish(workflowId, { name: confirmed.name });
      setStatusMessage(`已发布版本 v${ver.version_num} (#${ver.short_hash || ver.dsl_hash.slice(0, 12)})`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] }),
        queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] }),
      ]);
      onWorkflowChanged?.();
      handleOpenVersionApi(ver, true);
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
    setSingleNodeRuns({});
    beginManualStart();
    try {
      const run = await workflowsApi(session).startRun(workflowId, {
        trigger_type: triggerType,
        version_id: triggerType === "manual" ? versionId : null,
        inputs: runInputs,
      });
      commitStartedRun(run);
      if (triggerType === "manual" && !versionId) {
        void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
        void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
        onWorkflowChanged?.();
      }
      void refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      abortManualStart();
      setStatusMessage(err instanceof Error ? err.message : "启动失败");
    } finally {
      setBusy(null);
    }
  };

  const handleRespondReview = async (
    nodeId: string,
    approved: boolean,
    action?: "approve" | "reject" | "skip",
  ) => {
    if (!resolvedRunId) return;
    const resolvedAction = action ?? (approved ? "approve" : "reject");
    const targetInteraction =
      runtimeInteractions.find((item) => item.nodeId === nodeId) ?? activeInteraction;
    const pending = targetInteraction?.rawPending ?? {};
    const trimmedReason = reviewComment.trim();

    if (resolvedAction === "approve") {
      const fields = parseInteractionFields(pending);
      const missingFields = fields.filter((f) => f.required && !(reviewFieldValues[f.key] ?? "").trim());
      if (missingFields.length > 0) {
        setInvalidReviewFieldKeys(new Set(missingFields.map((f) => f.key)));
        setReviewCommentInvalid(false);
        const errMsg = `请填写必填项：${missingFields.map((f) => f.label).join("、")}`;
        setReviewValidationError(errMsg);
        setStatusMessage(errMsg);
        return;
      }
    }

    if (resolvedAction === "reject" && Boolean(pending.require_reason_on_reject) && !trimmedReason) {
      setInvalidReviewFieldKeys(new Set());
      setReviewCommentInvalid(true);
      const errMsg = "请填写拒绝审核原因后再提交";
      setReviewValidationError(errMsg);
      setStatusMessage(errMsg);
      return;
    }

    setReviewValidationError(null);
    setInvalidReviewFieldKeys(new Set());
    setReviewCommentInvalid(false);
    setBusy("review");
    setStatusMessage(null);
    try {
      const fallbackText =
        resolvedAction === "skip" ? "已跳过" : approved ? "确认通过" : "拒绝执行";
      const updatedRun = await workflowsApi(session).respondReview(resolvedRunId, nodeId, {
        approved,
        action: resolvedAction,
        comment: trimmedReason || fallbackText,
        reason: trimmedReason || fallbackText,
        values: reviewFieldValues,
        attachment_file_ids: reviewAttachments.map((a) => a.fileId),
      });
      commitUpdatedRun(updatedRun);
      setReviewComment("");
      setReviewFieldValues({});
      setReviewAttachments([]);
      const onRejectContinue = String(pending.on_reject ?? "cancel") === "continue";
      setStatusMessage(
        resolvedAction === "skip"
          ? "已跳过并继续执行"
          : approved
            ? "已批准继续执行"
            : onRejectContinue
              ? "已提交驳回结果，流程将沿下游分支继续"
              : "已拒绝并终止流程",
      );
      void refetchRunDetail();
      void refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "提交失败";
      setReviewValidationError(errMsg);
      setStatusMessage(errMsg);
    } finally {
      setBusy(null);
    }
  };

  const handleUploadReviewAttachment = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploadingReviewFile(true);
    try {
      const uploaded: RuntimeInteractionAttachment[] = [];
      for (const file of Array.from(files).slice(0, 5)) {
        const saved = await uploadLibraryFile(session, file);
        uploaded.push({ fileId: saved.file_id, filename: saved.filename });
      }
      setReviewAttachments((prev) => {
        const seen = new Set(prev.map((a) => a.fileId));
        return [...prev, ...uploaded.filter((u) => !seen.has(u.fileId))];
      });
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : "上传审核附件失败";
      setReviewValidationError(errMsg);
      setStatusMessage(errMsg);
    } finally {
      setUploadingReviewFile(false);
    }
  };

  const handleRecoverCredential = async (
    nodeId: string,
    pending: Record<string, unknown>,
    openWizard = true,
  ) => {
    if (!resolvedRunId) return;
    let targetConnectorId = String(pending.connector_id || "").trim() || null;

    if (openWizard) {
      const transport = String(pending.transport || "");
      const forbidPersonal = Boolean(pending.forbid_personal) || workflow?.visibility !== "personal";
      const domains = Array.isArray(pending.allowed_domains)
        ? (pending.allowed_domains as unknown[]).map((d) => String(d)).filter(Boolean)
        : [];
      const wizardMode: "auto" | "refresh_browser" | "create_browser" | "create_http_api" =
        transport === "http_session" && targetConnectorId
          ? "refresh_browser"
          : forbidPersonal
            ? "create_http_api"
            : "auto";
      const wizardScope: "personal" | "project" | "organization" =
        workflow?.visibility === "tenant" ? "organization" : (workflow?.visibility ?? "personal");

      const res = await modal.open(HttpCredentialWizardModal, {
        session,
        mode: wizardMode,
        scenarioId: pending.scenario_id ? String(pending.scenario_id) : null,
        defaultDomains: domains,
        defaultEndpointUrl: pending.target_url ? String(pending.target_url) : null,
        loginUrl: pending.login_url ? String(pending.login_url) : null,
        existingCredentialId: pending.credential_id ? String(pending.credential_id) : null,
        existingInstallationId: transport === "http_session" ? targetConnectorId : null,
        scope: wizardScope,
        projectId: workflow?.project_id ?? null,
        forbidPersonal,
      });
      if (!res?.changed) return;
      targetConnectorId = res.installationId ?? targetConnectorId;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["connectors"] }),
        queryClient.invalidateQueries({ queryKey: ["credentials"] }),
      ]);
    }

    setBusy("recover");
    setStatusMessage(null);
    try {
      const resumed = await workflowsApi(session).recoverCredential(resolvedRunId, nodeId, {
        connector_id: targetConnectorId,
        save_to_draft: saveRecoveryToDraft && !isViewingVersion && !workflow?.archived,
      });
      commitUpdatedRun(resumed);
      setStatusMessage("凭证校验已通过，正在从暂停节点原地续跑");
      await Promise.all([
        refetchRunDetail(),
        refetchRuns(),
        queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] }),
        queryClient.invalidateQueries({ queryKey: ["attention"] }),
      ]);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "凭证校验或续跑失败");
    } finally {
      setBusy(null);
    }
  };

  const handleResumeFailed = async (retryNodeId?: string, runIdOverride?: string) => {
    const targetRunId = runIdOverride ?? resolvedRunId;
    if (!targetRunId) return;
    setBusy("resume");
    setStatusMessage(null);
    try {
      const resumed = await workflowsApi(session).resumeRun(targetRunId, { retry_node_id: retryNodeId ?? null });
      commitUpdatedRun(resumed);
      setStatusMessage("已从中断节点恢复运行");
      void refetchRunDetail();
      void refetchRuns();
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "恢复失败");
    } finally {
      setBusy(null);
    }
  };

  const handleCancelRun = async (runId?: string) => {
    const targetRunId = runId ?? activeExecution?.workflow_run_id ?? resolvedRunId;
    if (!targetRunId) return;
    setBusy("cancel");
    setStatusMessage(null);
    try {
      const cancelled = await workflowsApi(session).cancelRun(targetRunId);
      commitUpdatedRun(cancelled);
      setStatusMessage("已请求取消运行");
      void refetchRunDetail();
      void refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "取消失败");
    } finally {
      setBusy(null);
    }
  };

  const selectedSpec = activeDsl?.nodes.find((n) => n.id === selectedNodeId) ?? null;
  const selectedRunNode = selectedNodeId ? (effectiveNodeRunMap.get(selectedNodeId) ?? null) : null;
  const contextMenuSpec =
    contextMenu && activeDsl ? (activeDsl.nodes.find((n) => n.id === contextMenu.nodeId) ?? null) : null;
  const selectedNodePendingInteraction = useMemo(
    () =>
      selectedSpec
        ? (runtimeInteractions.find((item) => item.nodeId === selectedSpec.id) ?? null)
        : null,
    [runtimeInteractions, selectedSpec],
  );
  useEffect(() => {
    if (selectedNodeId && !selectedSpec) setSelectedNodeId(null);
  }, [selectedSpec, selectedNodeId]);

  // Measure top banner stack height so floating left canvas controls stay aligned with the canvas toolbar.
  useEffect(() => {
    if (!onTopBannerHeightChange) return;
    const el = topBannerRef.current;
    if (!el) {
      onTopBannerHeightChange(0);
      return;
    }
    const report = () => onTopBannerHeightChange(Math.round(el.getBoundingClientRect().height));
    report();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(report);
    ro.observe(el);
    return () => {
      ro.disconnect();
      onTopBannerHeightChange(0);
    };
  }, [onTopBannerHeightChange, viewingVersion, liveProgress?.kind, failedRunSummary?.title]);

  const updateSelectedNode = (patch: Partial<WorkflowNodeSpec>) => {
    if (!dsl || !selectedNodeId || readOnly) return;
    commitDsl(patchWorkflowNode(dsl, selectedNodeId, patch));
  };

  const downloadFile = async (fileId: string, filename?: string) => {
    const res = await fetch(`/api/v1/files/${fileId}/content`, {
      headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
    });
    if (!res.ok) return;
    let resolvedName = filename?.trim() || "";
    if (!resolvedName) {
      const disposition = res.headers.get("content-disposition") ?? "";
      const utf8Match = disposition.match(/filename\*=UTF-8''([^;\s]+)/i);
      const quotedMatch = disposition.match(/filename="([^"]+)"/i);
      const plainMatch = disposition.match(/filename=([^;\s]+)/i);
      if (utf8Match?.[1]) {
        try {
          resolvedName = decodeURIComponent(utf8Match[1]);
        } catch {
          resolvedName = utf8Match[1];
        }
      } else if (quotedMatch?.[1]) {
        resolvedName = quotedMatch[1];
      } else if (plainMatch?.[1]) {
        resolvedName = plainMatch[1];
      }
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = resolvedName || fileId;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 15_000);
  };

  const isRunActive = Boolean(activeExecution) || startingRun;
  const blocked =
    !!busy || startingRun || !activeDsl || !!activeExecution || agentBusy || (!isViewingVersion && (dirty || saving));
  const publishDisabled =
    !!busy ||
    startingRun ||
    !dsl ||
    !!activeExecution ||
    agentBusy ||
    saving ||
    hasValidationErrors ||
    isViewingVersion ||
    !canEditWorkflow;
  const showMap =
    mapOverride ??
    (rfNodes.length >= 8 || (rfNodes.length >= 5 && new Set(rfEdges.map((edge) => edge.source)).size < rfEdges.length));
  const closeDetails = useCallback(() => {
    if (activeTabRef.current === "interaction") {
      handleCloseRuntimeInteraction();
      return;
    }
    if (activeTabRef.current === "debug") {
      closeDebugPanel();
      return;
    }
    setActiveTab(null);
    setSelectedNodeId(null);
    setStepPicker(null);
    inspectorTabRef.current = "basic";
    setViewportMode((m) => (m === "focus" ? "manual" : m));
  }, [handleCloseRuntimeInteraction, closeDebugPanel]);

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
        if (contextMenu) {
          e.preventDefault();
          setContextMenu(null);
        } else if (stepPicker) {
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
    contextMenu,
    stepPicker,
    undoStack.length,
  ]);
  const detailPanelOpen = Boolean(
    activeTab &&
      (activeTab === "interaction"
        ? Boolean(activeInteraction)
        : activeTab === "debug"
          ? Boolean(activeDsl)
          : activeTab !== "inspector" || selectedSpec),
  );
  const isInteractionOverlayOpen =
    detailPanelOpen && (activeTab === "interaction" || activeTab === "debug");

  useEffect(() => {
    if (!detailPanelOpen) {
      setRightOverlayInset(0);
      setInteractionOverlayWidth(0);
      return;
    }
    const measureOverlap = () => {
      const surface = canvasContainerRef.current;
      const panel = rightInspectorRef.current;
      if (!surface || !panel) {
        setRightOverlayInset(0);
        setInteractionOverlayWidth(0);
        return;
      }
      const sr = surface.getBoundingClientRect();
      const pr = panel.getBoundingClientRect();
      const overlap = Math.max(0, Math.round(sr.right - pr.left));
      if (activeTab === "interaction" || activeTab === "debug") {
        // Interaction and Debug drawers are strictly overlays: keep FitWorkflow rightInset = 0 for zero viewport shift,
        // while shifting ONLY the top-right canvas toolbar controls so they remain accessible.
        setRightOverlayInset(0);
        setInteractionOverlayWidth((prev) => (Math.abs(prev - overlap) >= 2 ? overlap : prev));
      } else {
        setInteractionOverlayWidth(0);
        setRightOverlayInset((prev) => (Math.abs(prev - overlap) >= 2 ? overlap : prev));
      }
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
          {viewingVersion ? `查看 v${viewingVersion.version_num}` : saving ? "保存中…" : dirty ? "待保存"
            : workflow && !workflow.archived ? "草稿已保存" : ""}
        </span>
      )}
      {!isDesignTab && hasValidationErrors && (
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
      {!isDesignTab && activeExecution && !liveProgress && (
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
                  {workflow.published_version_num != null && (
                    <span className="font-mono text-[10.5px] tabular-nums">v{workflow.published_version_num}</span>
                  )}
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
        {isDesignTab && workflow ? (
          <WorkflowTopToolbar
            session={session}
            workflowId={workflowId}
            archived={workflow.archived}
            archiveBusy={archiveBusy}
            debugOpen={activeTab === "debug"}
            debugDisabled={!activeDsl}
            runsActive={false}
            envOpen={activeTab === "env"}
            variablesOpen={activeTab === "state"}
            publishDisabled={publishDisabled}
            publishDisabledReason={
              !canEditWorkflow
                ? "当前工作流为只读权限，无法发布"
                : isViewingVersion
                  ? "请先切回当前草稿后再发布"
                  : hasValidationErrors
                  ? "请先处理检查清单中的必填配置项"
                  : saving
                    ? "草稿保存中，请稍候"
                    : undefined
            }
            latestVersionNum={workflow.latest_version_num}
            publishedVersionId={workflow.published_version_id}
            viewingVersionNum={viewingVersion?.version_num ?? null}
            versions={versions}
            selectedVersionId={selectedVersionId}
            dirty={dirty}
            isRunning={isRunActive}
            versionDisabled={busy !== null}
            canRenameVersion={!workflow.archived && canEditWorkflow}
            activeDsl={activeDsl}
            validationSummary={validationSummary}
            onToggleDebug={() => {
              if (activeTab === "debug") {
                closeDebugPanel();
              } else {
                openDebugPanel();
              }
            }}
            onToggleRuns={() => {
              persistDesignSession();
              onOpenWorkspaceTab?.("runs");
            }}
            onSelectRun={(runId) => {
              persistDesignSession();
              onOpenWorkspaceTab?.("runs", { runId });
            }}
            onToggleEnvVars={() => {
              setEditingEnvVar(null);
              setActiveTab((cur) => (cur === "env" ? null : "env"));
            }}
            onOpenSettings={() => {
              persistDesignSession();
              onOpenSettings?.();
            }}
            onToggleVariables={() => {
              setActiveTab((cur) => (cur === "state" ? null : "state"));
            }}
            onPublish={() => void handlePublish()}
            onOpenApi={() => {
              const target =
                viewingVersion ??
                versions.find((v) => v.version_id === workflow.published_version_id) ??
                versions[0] ??
                null;
              if (onOpenApiModal) {
                persistDesignSession();
                onOpenApiModal(target);
              } else if (target) {
                handleOpenVersionApi(target, false);
              }
            }}
            onToggleArchive={onToggleArchive}
            deleteAction={deleteAction}
            onSelectVersion={handleSelectVersion}
            onRenameVersion={handleRenameVersion}
            onOpenVersionApi={(ver) => handleOpenVersionApi(ver, false)}
            onFocusNode={(nodeId) => handleFocusNode(nodeId, "basic")}
          />
        ) : (
          <>
            {workflow && (
              <WorkflowVersionSwitcher
                versions={versions}
                selectedVersionId={selectedVersionId}
                publishedVersionId={workflow.published_version_id}
                dirty={dirty}
                isRunning={isRunActive}
                disabled={busy !== null}
                canRename={!workflow.archived && canEditWorkflow}
                onSelectVersion={handleSelectVersion}
                onRenameVersion={handleRenameVersion}
                onOpenVersionApi={(ver) => handleOpenVersionApi(ver, false)}
              />
            )}
            {!workflow?.archived && (
              <>
                <button
                  type="button"
                  data-testid="workflow-run-btn"
                  title={
                    isRunActive
                      ? "工作流正在运行中"
                      : viewingVersion
                        ? `按版本 v${viewingVersion.version_num} 运行`
                        : workflow?.published_version_id
                          ? `按已发布版本${workflow.published_version_num != null ? " v" + workflow.published_version_num : ""} 运行`
                          : "发布当前草稿并运行"
                  }
                  disabled={blocked || hasValidationErrors}
                  onClick={() => void handleStartRun("manual")}
                  className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg bg-neutral-900 px-2.5 text-xs font-medium text-white enabled:hover:bg-neutral-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900 dark:enabled:hover:bg-neutral-200"
                >
                  {isRunActive ? (
                    <>
                      <Loader2 className="size-3.5 shrink-0 animate-spin motion-reduce:animate-none" /> 运行中
                    </>
                  ) : (
                    <>
                      <Play className="size-3.5 shrink-0" /> 运行
                    </>
                  )}
                </button>
                <button
                  type="button"
                  title={isViewingVersion ? "切回当前草稿后可发布新版本" : "将当前草稿固化为新的发布版本"}
                  disabled={publishDisabled}
                  onClick={() => void handlePublish()}
                  className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-border px-2.5 text-xs text-foreground enabled:hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Upload className="size-3.5 shrink-0" /> 发布
                </button>
              </>
            )}
            {workflow && (
              <button
                type="button"
                data-testid="workflow-api-integration-btn"
                title="查看固定版本 API 调用地址、API Key 与调用示例"
                onClick={() => {
                  const target =
                    viewingVersion ??
                    versions.find((v) => v.version_id === workflow.published_version_id) ??
                    versions[0] ??
                    null;
                  if (onOpenApiModal) {
                    persistDesignSession();
                    onOpenApiModal(target);
                  } else if (target) {
                    handleOpenVersionApi(target, false);
                  }
                }}
                className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-border px-2.5 text-xs text-foreground transition-colors hover:bg-muted"
              >
                <Code2 className="size-3.5 shrink-0" /> API
              </button>
            )}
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

      <div ref={topBannerRef} className="shrink-0">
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
            {!workflow?.archived && canEditWorkflow && (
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

      {!isDesignTab && (
        <WorkflowLiveExecutionBanner
          progress={liveProgress}
          failedSummary={failedRunSummary}
          onLocateNode={handleLocateNode}
          onFollowActiveRun={followActiveRun}
          onCancelRun={() => void handleCancelRun()}
          cancelling={busy === "cancel"}
          onRetryFailed={(nodeId) => void handleResumeFailed(nodeId)}
          retrying={busy === "resume"}
          activeInteraction={activeInteraction}
          interactionCount={waitingInteractions.length}
          interactionPanelOpen={isInteractionOverlayOpen}
          onToggleInteractionPanel={activeInteraction ? handleToggleRuntimeInteraction : undefined}
        />
      )}
      </div>

      <div className="@container relative flex min-h-0 flex-1 overflow-hidden">
        <div
          ref={canvasContainerRef}
          data-testid="workflow-canvas-surface"
          className="relative min-w-0 flex-1 overflow-hidden rounded-xl bg-[var(--wf-canvas-bg)]"
        >
          <div
            data-testid="workflow-canvas-toolbar"
            style={
              topLeftInset || isInteractionOverlayOpen
                ? {
                    ...(topLeftInset ? { left: `${topLeftInset}px` } : {}),
                    ...(isInteractionOverlayOpen && interactionOverlayWidth > 0
                      ? { right: `${interactionOverlayWidth + 12}px` }
                      : {}),
                  }
                : undefined
            }
            className="pointer-events-none absolute top-3 right-3 left-3 z-10 flex flex-wrap items-center justify-between gap-1.5 text-xs transition-[left,right] duration-150 ease-out"
          >
            {isViewingVersion || !canEditWorkflow ? (
              <div
                data-wf-canvas-overlay="true"
                data-testid="workflow-canvas-readonly-pill"
                className="pointer-events-auto flex h-10 items-center gap-2 rounded-xl border border-indigo-500/30 bg-background/95 px-3 text-xs text-indigo-700 shadow-sm dark:text-indigo-300"
              >
                <span className="size-1.5 rounded-full bg-indigo-500" />
                <span className="font-medium">
                  {isViewingVersion ? "只读快照 · 仅可查看，不可编辑" : "只读权限 · 仅可查看，不可编辑"}
                </span>
              </div>
            ) : (
            <fieldset
              disabled={readOnly}
              data-wf-canvas-overlay="true"
              className="pointer-events-auto flex h-10 items-center gap-1 rounded-xl border border-border/70 bg-background/95 px-1.5 shadow-sm disabled:opacity-60"
            >
              <div
                className="relative"
                onMouseEnter={() => {
                  if (readOnly || pendingPlacement) return;
                  clearPickerHoverTimer();
                  setStepPicker((cur) => {
                    if (cur) return cur;
                    stepPickerFromHoverRef.current = true;
                    return {};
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
                  data-testid="workflow-add-node-btn"
                  onClick={() => {
                    clearPickerHoverTimer();
                    setPendingPlacement(null);
                    if (stepPicker && stepPickerFromHoverRef.current) {
                      stepPickerFromHoverRef.current = false;
                      return;
                    }
                    stepPickerFromHoverRef.current = false;
                    setStepPicker((cur) => (cur ? null : {}));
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
                      {availableStepPickerItems(
                        dsl,
                        Boolean(stepPicker.source || stepPicker.edgeIndex !== undefined),
                      ).map((item) => {
                        const Icon = nodeSpecIcon(item.type, item.httpEntryKind);
                        const isDisabled = Boolean(item.disabled);
                        return (
                          <button
                            key={item.key}
                            type="button"
                            disabled={isDisabled}
                            aria-disabled={isDisabled || undefined}
                            data-disabled={isDisabled ? "true" : undefined}
                            data-testid={`workflow-add-step-${item.key}`}
                            title={isDisabled ? item.description : undefined}
                            onClick={(e) => {
                              if (isDisabled) return;
                              e.stopPropagation();
                              const capturedLoc: StepLocation | undefined =
                                stepPicker &&
                                (stepPicker.source ||
                                  stepPicker.branch ||
                                  stepPicker.edgeIndex !== undefined)
                                  ? { ...stepPicker }
                                  : undefined;
                              stepPickerFromHoverRef.current = false;
                              setStepPicker(null);
                              setPendingPlacement({
                                type: item.type,
                                label: item.label,
                                description: item.description,
                                iconTone: item.iconTone,
                                httpEntryKind: item.httpEntryKind,
                                location: capturedLoc,
                                initialPointer: { x: e.clientX, y: e.clientY },
                              });
                            }}
                            className={`flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-xs ${
                              isDisabled
                                ? "cursor-not-allowed opacity-45 grayscale"
                                : "cursor-pointer hover:bg-muted"
                            }`}
                          >
                            <span
                              className={`flex size-7 shrink-0 items-center justify-center rounded-lg shadow-2xs ${item.iconTone ?? NODE_ICON_TONES[item.type]}`}
                            >
                              <Icon className="size-3.5" />
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center justify-between gap-1.5">
                                <span className={`truncate font-medium ${isDisabled ? "text-muted-foreground" : "text-foreground"}`}>
                                  {item.label}
                                </span>
                                {item.disabledReason && (
                                  <span className="shrink-0 rounded border border-border/80 bg-muted px-1 py-0.25 text-[9.5px] font-medium text-muted-foreground">
                                    {item.disabledReason}
                                  </span>
                                )}
                              </span>
                              <span className="block truncate text-[10px] text-muted-foreground">
                                {item.description}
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
            )}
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
              {(isDesignTab
                ? ([] as const)
                : ([
                    ["state", "共享状态", Layers],
                    ["runs", "运行历史", History],
                    ["versions", "版本管理", Upload],
                    ["schedules", "定时配置", Clock],
                  ] as const)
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
                onPaneClick={() => {
                  setContextMenu(null);
                  if (activeTabRef.current === "debug") return;
                  closeDetails();
                }}
                minZoom={0.02}
                edges={rfEdges}
                onNodesChange={handleNodesChange}
                onInit={(instance) => {
                  reactFlowRef.current = instance;
                  if (restoredSession?.viewport) {
                    void instance.setViewport(restoredSession.viewport);
                    zoom.current = restoredSession.viewport.zoom;
                  } else {
                    zoom.current = instance.getZoom();
                  }
                }}
                onMoveStart={(event) => {
                  setContextMenu(null);
                  if (event !== null) handleUserViewportInteract();
                }}
                onMove={(_, viewport) => {
                  zoom.current = viewport.zoom;
                  savedViewportRef.current = viewport;
                }}
                onMoveEnd={(_, viewport) => {
                  savedViewportRef.current = viewport;
                  persistDesignSession({ viewport });
                }}
                onEdgesChange={onRfEdgesChange}
                onEdgesDelete={handleEdgesDelete}
                onEdgeClick={(_, edge) => {
                  setContextMenu(null);
                  if (readOnly) return;
                  if (edge.data?.edgeKind === "loop_back" && typeof edge.data.edgeIndex === "number") {
                    handleEditLoopEdge(edge.data.edgeIndex);
                  }
                }}
                isValidConnection={handleIsValidConnection}
                onConnect={handleConnect}
                onNodeClick={(_, node) => {
                  setContextMenu(null);
                  handleCanvasNodeClick(node.id);
                }}
                onNodeContextMenu={(event, node) => {
                  event.preventDefault();
                  event.stopPropagation();
                  setStepPicker(null);
                  setHoverFocus(null);
                  setContextMenu({
                    nodeId: node.id,
                    x: event.clientX,
                    y: event.clientY,
                  });
                }}
                nodeTypes={nodeTypes}
                edgeTypes={edgeTypes}
                connectionLineType={ConnectionLineType.Bezier}
                connectionLineStyle={{ stroke: "#155EEF", strokeWidth: 1.85 }}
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
                  rightInset={isInteractionOverlayOpen ? 0 : rightOverlayInset}
                  topInset={58}
                  viewportMode={viewportMode}
                  focusedNodeId={selectedNodeId}
                  focusSeq={focusSeq}
                />
                {showMap && (
                  <WorkflowOverview
                    colors={NODE_MINIMAP_COLORS}
                    nodeRunMap={effectiveNodeRunMap}
                    onUserInteract={handleUserViewportInteract}
                  />
                )}
              </ReactFlow>
            </WorkflowHighlightContext.Provider>
          )}
          {pendingPlacement && (
            <>
              <div
                data-testid="workflow-placement-overlay"
                role="region"
                aria-label={`放置节点 ${pendingPlacement.label}`}
                onClick={(e) => {
                  e.stopPropagation();
                  const flowPos = reactFlowRef.current
                    ? reactFlowRef.current.screenToFlowPosition({ x: e.clientX, y: e.clientY })
                    : (() => {
                        const rect = canvasContainerRef.current?.getBoundingClientRect();
                        return {
                          x: rect ? e.clientX - rect.left : 220,
                          y: rect ? e.clientY - rect.top : 160,
                        };
                      })();
                  const dropPos = {
                    x: flowPos.x - WORKFLOW_NODE_TOKENS.widthPx / 2,
                    y: flowPos.y - 34,
                  };
                  handleAddNode(
                    pendingPlacement.type,
                    {
                      ...(pendingPlacement.location ?? {}),
                      position: dropPos,
                      exactPosition: true,
                    },
                    pendingPlacement.httpEntryKind,
                  );
                  setPendingPlacement(null);
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setPendingPlacement(null);
                }}
                className="absolute inset-0 z-30 cursor-crosshair"
              >
                <div className="pointer-events-none flex justify-center pt-3">
                  <div className="pointer-events-auto inline-flex items-center gap-2 rounded-full border border-[#155EEF]/40 bg-background/95 px-3 py-1.5 text-xs text-foreground shadow-md backdrop-blur-sm">
                    <span className="size-1.5 rounded-full bg-[#155EEF]" />
                    <span>
                      点击画布放置「<strong className="font-semibold">{pendingPlacement.label}</strong>」
                    </span>
                    <span className="text-[11px] text-muted-foreground">Esc / 右键取消</span>
                    <button
                      type="button"
                      data-testid="workflow-placement-cancel"
                      onClick={(e) => {
                        e.stopPropagation();
                        setPendingPlacement(null);
                      }}
                      className="ml-0.5 cursor-pointer rounded-md px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      取消
                    </button>
                  </div>
                </div>
              </div>
              {typeof document !== "undefined" &&
                createPortal(
                  (() => {
                    const GhostIcon = nodeSpecIcon(
                      pendingPlacement.type,
                      pendingPlacement.httpEntryKind,
                    );
                    return (
                      <div
                        ref={placementGhostRef}
                        data-testid="workflow-placement-ghost"
                        style={{
                          width: WORKFLOW_NODE_TOKENS.widthPx,
                          left: -(WORKFLOW_NODE_TOKENS.widthPx / 2),
                          top: -34,
                        }}
                        className="pointer-events-none fixed z-[140] select-none rounded-xl border border-[#155EEF]/70 bg-background/90 px-3 py-2.5 shadow-xl ring-2 ring-[#155EEF]/20 backdrop-blur-xs"
                      >
                        <div className="flex items-center gap-2.5">
                          <span
                            className={`flex size-7 shrink-0 items-center justify-center rounded-lg shadow-2xs ${
                              pendingPlacement.iconTone ?? NODE_ICON_TONES[pendingPlacement.type]
                            }`}
                          >
                            <GhostIcon className="size-3.5" />
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-xs font-semibold text-foreground">
                              {pendingPlacement.label}
                            </div>
                            <div className="truncate text-[10.5px] text-muted-foreground">
                              点击画布放置
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  })(),
                  document.body,
                )}
            </>
          )}
          {contextMenu && contextMenuSpec && activeDsl && (
            <WorkflowNodeContextMenu
              spec={contextMenuSpec}
              x={contextMenu.x}
              y={contextMenu.y}
              readOnly={readOnly}
              canDelete={canDeleteNode(activeDsl, contextMenuSpec.id)}
              runningSingleNode={runningSingleNodeId === contextMenuSpec.id}
              canRunSingleNode={
                !readOnly &&
                !workflow?.archived &&
                contextMenuSpec.type !== "http_request" &&
                !runningSingleNodeId
              }
              runDisabledReason={
                isViewingVersion
                  ? "只读快照不支持单节点调试"
                  : !canEditWorkflow
                    ? "当前工作流为只读权限"
                    : workflow?.archived
                    ? "工作流已归档"
                    : contextMenuSpec.type === "http_request"
                      ? "该节点类型当前已禁用"
                      : runningSingleNodeId
                        ? "已有节点正在运行"
                        : undefined
              }
              onRunSingle={() => {
                setContextMenu(null);
                void handleRunSingleNode(contextMenuSpec);
              }}
              onReference={() => {
                setContextMenu(null);
                onReferenceNode?.(toReferencedWorkflowNode(contextMenuSpec));
              }}
              onDuplicate={() => {
                setContextMenu(null);
                handleDuplicateNode(contextMenuSpec);
              }}
              onDelete={() => {
                setContextMenu(null);
                void handleRequestDeleteNode(contextMenuSpec);
              }}
              onClose={() => setContextMenu(null)}
            />
          )}
        </div>

        {/* Side-by-side floating Add/Edit Env Variable card (docked left of 环境变量 drawer) */}
        {detailPanelOpen && activeTab === "env" && editingEnvVar !== null && dsl && !readOnly && (
          <div
            data-wf-canvas-overlay="true"
            className="absolute top-3 right-[calc(min(27rem,calc(100%-1.5rem))+20px)] z-20 sm:right-[430px] lg:right-[450px]"
          >
            <EnvVarEditorCard
              key={editingEnvVar === "new" ? "new" : editingEnvVar.id}
              initial={editingEnvVar === "new" ? null : editingEnvVar}
              existingNames={(dsl.env_vars ?? []).map((v) => v.name)}
              onCancel={() => setEditingEnvVar(null)}
              onSave={(saved) => {
                const prevList = dsl.env_vars ?? [];
                const exists = prevList.some((v) => v.id === saved.id);
                const nextList = exists
                  ? prevList.map((v) => (v.id === saved.id ? saved : v))
                  : [...prevList, saved];
                commitDsl({ ...dsl, env_vars: nextList });
                setEditingEnvVar(null);
              }}
            />
          </div>
        )}

        {detailPanelOpen && activeTab && (
          <section
            ref={rightInspectorRef}
            aria-label="工作流详情"
            data-panel-context={activeTab}
            data-wf-canvas-overlay="true"
            className="absolute top-3 right-3 bottom-3 z-20 flex w-[min(27rem,calc(100%-1.5rem))] shrink-0 flex-col overflow-hidden rounded-2xl border border-border/80 bg-background/95 shadow-2xl backdrop-blur-sm dark:border-white/[0.1] dark:bg-[#1c1d21]/95 sm:w-[410px] lg:w-[430px]"
          >
            {isDesignTab && activeTab === "debug" && activeDsl ? (
              <WorkflowDebugDrawer
                session={session}
                workflowId={workflowId}
                activeDsl={activeDsl}
                draftFingerprint={draftFingerprint}
                debugSessionId={debugSessionId}
                debugDraftFingerprint={debugDraftFingerprint}
                debugRunDetail={debugRunDetail}
                singleNodeResult={debugSingleNodeResult}
                selectedNodeId={selectedNodeId}
                running={debugBusy || Boolean(runningSingleNodeId)}
                errorMessage={debugError}
                onSelectNode={(nid) => setSelectedNodeId(nid)}
                onEditNode={(nid) => {
                  setSelectedNodeId(nid);
                  inspectorTabRef.current = "basic";
                  setActiveTab("inspector");
                  setInspectorSectionReq((prev) => ({ tab: "basic", seq: (prev?.seq ?? 0) + 1 }));
                }}
                onStartDebugRun={handleStartInCanvasDebugRun}
                onRunSingleNode={handleRunInCanvasSingleNode}
                onSelectHistoryDebugRun={handleSelectHistoryDebugRun}
                onRespondDebugReview={handleRespondInCanvasDebugReview}
                onCancelDebugRun={handleCancelInCanvasDebugRun}
                onClearResult={clearDebugSession}
                onClose={closeDebugPanel}
                onDownloadFile={(fileId, filename) => void downloadFile(fileId, filename)}
              />
            ) : !isDesignTab && activeTab === "interaction" && activeInteraction ? (
              <WorkflowRuntimeInteractionPanel
                interactions={runtimeInteractions}
                activeInteraction={activeInteraction}
                activeDsl={activeDsl}
                busy={busy}
                canSaveRecoveryToDraft={!isViewingVersion && !workflow?.archived}
                saveRecoveryToDraft={saveRecoveryToDraft}
                onSaveRecoveryToDraftChange={setSaveRecoveryToDraft}
                review={{
                  fieldValues: reviewFieldValues,
                  comment: reviewComment,
                  attachments: reviewAttachments,
                  uploadingAttachment: uploadingReviewFile,
                  validationError: reviewValidationError,
                  invalidFieldKeys: invalidReviewFieldKeys,
                  commentInvalid: reviewCommentInvalid,
                  onFieldChange: (key, value) => {
                    setReviewFieldValues((prev) => ({ ...prev, [key]: value }));
                    if (invalidReviewFieldKeys.has(key)) {
                      setInvalidReviewFieldKeys((prev) => {
                        const next = new Set(prev);
                        next.delete(key);
                        return next;
                      });
                    }
                    if (reviewValidationError) setReviewValidationError(null);
                  },
                  onCommentChange: (value) => {
                    setReviewComment(value);
                    if (reviewCommentInvalid && value.trim()) setReviewCommentInvalid(false);
                    if (reviewValidationError) setReviewValidationError(null);
                  },
                  onUploadFiles: (files) => handleUploadReviewAttachment(files),
                  onRemoveAttachment: (fileId) =>
                    setReviewAttachments((prev) => prev.filter((a) => a.fileId !== fileId)),
                  onSubmitReview: (approved, action) =>
                    handleRespondReview(activeInteraction.nodeId, approved, action),
                }}
                onSelectInteraction={(nodeId) => setSelectedInteractionNodeId(nodeId)}
                onClose={handleCloseRuntimeInteraction}
                onLocateNode={handleLocateNode}
                onInspectNodeExecution={(nodeId) => handleFocusNode(nodeId, "execution")}
                onInspectNodeConfig={(nodeId) => handleFocusNode(nodeId, "basic")}
                onDownloadFile={(fileId, filename) => downloadFile(fileId, filename)}
                onRecoverCredential={(nodeId, pending, openWizard) =>
                  handleRecoverCredential(nodeId, pending, openWizard)
                }
                onResumeFailed={(nodeId) => handleResumeFailed(nodeId)}
              />
            ) : activeTab === "inspector" && selectedSpec && activeDsl && graph ? (
              <WorkflowNodeInspector
                session={session}
                workflowId={workflowId}
                workflowVisibility={workflow?.visibility ?? "personal"}
                workflowProjectId={workflow?.project_id ?? null}
                dsl={activeDsl}
                graph={graph}
                spec={selectedSpec}
                readOnly={readOnly}
                scopedVariables={scopedVariables}
                incomingSources={incomingSources}
                nodeIssues={validationSummary.byNode.get(selectedSpec.id) ?? []}
                selectedRunNode={selectedRunNode}
                selectedRunId={isDesignTab ? debugSessionId : resolvedRunId}
                pendingInteraction={isDesignTab ? null : selectedNodePendingInteraction}
                onOpenRuntimeInteraction={handleOpenRuntimeInteraction}
                requestedSectionTab={inspectorSectionReq}
                onSectionTabChange={handleInspectorTabChange}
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
                onRetryRun={(nodeId) => void handleResumeFailed(nodeId)}
                onRunSingleNode={() => void handleRunSingleNode(selectedSpec)}
                runningSingleNode={runningSingleNodeId === selectedSpec.id}
                canRunSingleNode={
                  !readOnly &&
                  !workflow?.archived &&
                  selectedSpec.type !== "http_request" &&
                  !runningSingleNodeId
                }
                showBackToDebug={isDesignTab && debugPanelOpen}
                onBackToDebug={() => setActiveTab("debug")}
                onRecoverCredential={(nodeId, pending, openWizard) =>
                  void handleRecoverCredential(nodeId, pending, openWizard)
                }
                onDownloadFile={(fileId, filename) => void downloadFile(fileId, filename)}
              />
            ) : activeTab === "state" && activeDsl ? (
              <SystemVariablesPanel
                dsl={activeDsl}
                readOnly={readOnly}
                onCommitDsl={commitDsl}
                onClose={closeDetails}
              />
            ) : activeTab === "env" && activeDsl ? (
              <EnvironmentVariablesPanel
                dsl={activeDsl}
                readOnly={readOnly}
                editingVar={editingEnvVar}
                onStartCreate={() => setEditingEnvVar("new")}
                onStartEdit={(item) => setEditingEnvVar(item)}
                onDelete={(id) => {
                  if (!dsl) return;
                  commitDsl({
                    ...dsl,
                    env_vars: (dsl.env_vars ?? []).filter((v) => v.id !== id),
                  });
                  if (editingEnvVar && editingEnvVar !== "new" && editingEnvVar.id === id) {
                    setEditingEnvVar(null);
                  }
                }}
                onOpenSettings={
                  onOpenSettings
                    ? () => {
                        persistDesignSession();
                        onOpenSettings();
                      }
                    : undefined
                }
                onClose={closeDetails}
              />
            ) : (
            <>
            <div className="flex items-center justify-between border-b border-border/60 px-4 py-2 text-sm font-medium">
              <div className="flex items-center gap-2">
                <span>
                  {{ interaction: "运行时交互", inspector: "节点配置", debug: "试运行", state: "系统变量", env: "环境变量", runs: "运行历史", versions: "版本管理", schedules: "定时配置" }[activeTab]}
                </span>
              </div>
              <button aria-label="关闭详情" className="rounded-lg p-1 hover:bg-muted" onClick={closeDetails}>
                <X className="size-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-4 text-xs [overflow-wrap:anywhere]">
              {activeTab === "runs" && (
                <WorkflowExecutionTrace
                  runs={runs}
                  selectedRunId={resolvedRunId}
                  activeRunId={activeExecution?.workflow_run_id ?? null}
                  runDetail={runDetail}
                  activeDsl={activeDsl}
                  onSelectRun={(runId) => {
                    setSingleNodeRuns({});
                    pinHistoryRun(runId);
                  }}
                  onSelectNode={(nodeId, openExecutionTab) =>
                    handleFocusNode(nodeId, openExecutionTab ? "execution" : undefined)
                  }
                  onRetryRun={(runId) => void handleResumeFailed(undefined, runId)}
                  onCancelRun={(runId) => void handleCancelRun(runId)}
                  retrying={busy === "resume"}
                  cancelling={busy === "cancel"}
                />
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
            </>
            )}
          </section>
        )}
      </div>
    </aside>
  );
}
