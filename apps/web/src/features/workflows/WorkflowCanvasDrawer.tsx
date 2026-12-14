"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEdge,
  Background,
  BaseEdge,
  Controls,
  getSmoothStepPath,
  Handle,
  NodeToolbar,
  Position,
  ReactFlow,
  type Connection,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
  useEdgesState,
  useNodesState,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK from "elkjs/lib/elk.bundled.js";
import {
  AlertCircle,
  Check,
  Clock,
  Download,
  FlaskConical,
  History,
  LayoutGrid,
  Loader2,
  Pause,
  Play,
  Plus,
  Redo2,
  RotateCcw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type AuthSession,
  type WorkflowDSL,
  type WorkflowNodeRunItem,
  type WorkflowNodeSpec,
  type WorkflowNodeType,
  type WorkflowRunStatus,
  workflowsApi,
} from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { nodeTypeIcon, workflowStatusMeta } from "./WorkflowCard";

const NODE_TYPE_LABELS: Record<WorkflowNodeType, string> = {
  input: "输入",
  agent: "Agent",
  knowledge: "知识检索",
  tool: "工具",
  condition: "条件路由",
  parallel: "并行",
  merge: "汇总",
  human_review: "人工确认",
  output: "成果输出",
};

interface FlowNodeData extends Record<string, unknown> {
  spec: WorkflowNodeSpec;
  nodeStatus?: WorkflowRunStatus;
  onDelete: (id: string) => void;
  onInspect: (id: string) => void;
}

/**
 * Calm React Flow UI BaseNode + NodeStatusIndicator + NodeHeader + NodeToolbar.
 * Strict attention management: shows ONLY node icon, title, and restrained status icon.
 * Zero JSON dumps, zero token counters, zero raw logs on the canvas node card.
 */
function WorkflowNodeCard({ data, selected }: NodeProps<Node<FlowNodeData>>) {
  const spec = data.spec;
  const status = data.nodeStatus;
  const Icon = nodeTypeIcon(spec.type);

  const ringClass =
    status === "RUNNING"
      ? "border-indigo-500 ring-2 ring-indigo-500/20"
      : status === "WAITING_APPROVAL" || status === "WAITING_INPUT"
        ? "border-amber-500/80 ring-2 ring-amber-500/15"
        : status === "FAILED"
          ? "border-destructive ring-2 ring-destructive/15"
          : selected
            ? "border-foreground/60 ring-2 ring-foreground/10"
            : "border-border";

  return (
    <div
      data-testid={`wf-node-${spec.id}`}
      className={`relative flex w-[210px] items-center gap-2.5 rounded-xl border bg-background px-3 py-2.5 shadow-xs transition-all ${ringClass} ${
        status === "SKIPPED" ? "opacity-50" : ""
      }`}
    >
      <NodeToolbar isVisible={selected} position={Position.Top} className="flex items-center gap-1 rounded-lg border border-border bg-background p-1 shadow-sm">
        <button
          type="button"
          title="查看详情"
          aria-label={`配置节点 ${spec.title || spec.id}`}
          onClick={() => data.onInspect(spec.id)}
          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <SlidersHorizontal className="size-3.5" />
        </button>
        <button
          type="button"
          title="删除节点"
          aria-label={`删除节点 ${spec.title || spec.id}`}
          onClick={() => data.onDelete(spec.id)}
          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
        >
          <Trash2 className="size-3.5" />
        </button>
      </NodeToolbar>

      <Handle type="target" position={Position.Left} className="!size-2 !border-background !bg-muted-foreground/70" />
      <div className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-muted text-foreground/80">
        <Icon className="size-3.5" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-xs font-medium text-foreground">{spec.title || spec.id}</div>
        <div className="truncate text-[10px] text-muted-foreground">{NODE_TYPE_LABELS[spec.type]}</div>
      </div>
      <div className="shrink-0">
        {status === "RUNNING" ? (
          <Loader2 className="size-3.5 animate-spin text-indigo-500" aria-label="执行中" />
        ) : status === "COMPLETED" ? (
          <Check className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-label="已完成" />
        ) : status === "WAITING_APPROVAL" || status === "WAITING_INPUT" ? (
          <ShieldCheck className="size-3.5 text-amber-500" aria-label="等待确认" />
        ) : status === "FAILED" ? (
          <AlertCircle className="size-3.5 text-destructive" aria-label="执行失败" />
        ) : null}
      </div>
      <Handle type="source" position={Position.Right} className="!size-2 !border-background !bg-muted-foreground/70" />
    </div>
  );
}

function WorkflowDataEdge(props: EdgeProps) {
  const [edgePath, labelX, labelY] = getSmoothStepPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    sourcePosition: props.sourcePosition,
    targetX: props.targetX,
    targetY: props.targetY,
    targetPosition: props.targetPosition,
    borderRadius: 12,
  });
  return (
    <>
      <BaseEdge id={props.id} path={edgePath} style={props.style} markerEnd={props.markerEnd} />
      {props.label && (
        <foreignObject
          width={64}
          height={22}
          x={labelX - 32}
          y={labelY - 11}
          className="pointer-events-none overflow-visible"
        >
          <div className="flex justify-center">
            <span className="rounded-full border border-border bg-background/95 px-1.5 py-0.5 text-[10px] text-muted-foreground">
              {String(props.label)}
            </span>
          </div>
        </foreignObject>
      )}
    </>
  );
}

const nodeTypes = { workflowNode: WorkflowNodeCard };
const edgeTypes = { workflowEdge: WorkflowDataEdge };

async function runElkLayout(dsl: WorkflowDSL): Promise<Map<string, { x: number; y: number }>> {
  const elk = new ELK();
  const graph = await elk.layout({
    id: "workflow-root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.spacing.nodeNode": "36",
      "elk.layered.spacing.nodeNodeBetweenLayers": "64",
    },
    children: dsl.nodes.map((n) => ({ id: n.id, width: 210, height: 56 })),
    edges: dsl.edges.map((e, i) => ({ id: `e_${i}`, sources: [e.source], targets: [e.target] })),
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
  onClose,
  onWorkflowChanged,
}: {
  session: AuthSession;
  workflowId: string;
  initialRunId?: string | null;
  onClose: () => void;
  onWorkflowChanged?: () => void;
}) {
  const { theme } = useTheme();
  const queryClient = useQueryClient();

  const [dsl, setDsl] = useState<WorkflowDSL | null>(null);
  const [undoStack, setUndoStack] = useState<WorkflowDSL[]>([]);
  const [redoStack, setRedoStack] = useState<WorkflowDSL[]>([]);
  const [dirty, setDirty] = useState(false);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"inspector" | "runs" | "schedules">("inspector");
  const [activeRunId, setActiveRunId] = useState<string | null>(initialRunId);
  const [busy, setBusy] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [reviewComment, setReviewComment] = useState("");
  const [showAddNode, setShowAddNode] = useState(false);

  // Schedule creation form state
  const [schedName, setSchedName] = useState("");
  const [schedPreset, setSchedPreset] = useState<"daily" | "weekly" | "custom">("weekly");
  const [schedCron, setSchedCron] = useState("0 17 * * 5");
  const [schedTz, setSchedTz] = useState("Asia/Shanghai");

  const [rfNodes, setRfNodes, onRfNodesChange] = useNodesState<Node<FlowNodeData>>([]);
  const [rfEdges, setRfEdges, onRfEdgesChange] = useEdgesState<Edge>([]);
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

  // Initialize local draft DSL from server
  useEffect(() => {
    if (!workflow) return;
    if (layoutSeededRef.current !== workflow.workflow_id) {
      setDsl(workflow.draft_dsl);
      setUndoStack([]);
      setRedoStack([]);
      setDirty(false);
      layoutSeededRef.current = workflow.workflow_id;
    }
  }, [workflow]);

  // Sync external initialRunId changes (e.g. clicking an Attention item)
  useEffect(() => {
    if (initialRunId) setActiveRunId(initialRunId);
  }, [initialRunId]);

  const commitDsl = useCallback((next: WorkflowDSL) => {
    setDsl((prev) => {
      if (prev) setUndoStack((u) => [...u.slice(-24), prev]);
      return next;
    });
    setRedoStack([]);
    setDirty(true);
  }, []);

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

  // Build React Flow nodes & edges whenever DSL or run overlay updates
  useEffect(() => {
    if (!dsl) return;
    let cancelled = false;
    const hasAllPositions = dsl.nodes.every((n) => n.position && typeof n.position.x === "number");

    const buildGraph = async () => {
      const positions = hasAllPositions
        ? new Map(dsl.nodes.map((n) => [n.id, { x: n.position!.x, y: n.position!.y }]))
        : await runElkLayout(dsl);
      if (cancelled) return;

      const nextNodes: Node<FlowNodeData>[] = dsl.nodes.map((spec, idx) => ({
        id: spec.id,
        type: "workflowNode",
        position: positions.get(spec.id) ?? { x: idx * 250, y: 80 },
        data: {
          spec,
          nodeStatus: nodeRunMap.get(spec.id)?.status,
          onDelete: handleDeleteNode,
          onInspect: (id: string) => {
            setSelectedNodeId(id);
            setActiveTab("inspector");
          },
        },
      }));

      const nextEdges: Edge[] = dsl.edges.map((e, idx) => {
        const srcStatus = nodeRunMap.get(e.source)?.status;
        const tgtStatus = nodeRunMap.get(e.target)?.status;
        const activeFlow = srcStatus === "COMPLETED" && tgtStatus === "RUNNING";
        return {
          id: `${e.source}->${e.target}#${idx}`,
          source: e.source,
          target: e.target,
          type: "workflowEdge",
          animated: activeFlow,
          label: e.condition_label ?? undefined,
          style: {
            stroke: activeFlow ? "#6366f1" : tgtStatus === "SKIPPED" ? "#a3a3a3" : "#737373",
            strokeWidth: activeFlow ? 2 : 1.5,
            strokeDasharray: tgtStatus === "SKIPPED" ? "4 4" : undefined,
          },
        };
      });

      setRfNodes(nextNodes);
      setRfEdges(nextEdges);
    };

    void buildGraph();
    return () => {
      cancelled = true;
    };
  }, [dsl, handleDeleteNode, nodeRunMap, setRfEdges, setRfNodes]);

  const handleAutoLayout = async () => {
    if (!dsl) return;
    const positions = await runElkLayout(dsl);
    commitDsl({
      ...dsl,
      nodes: dsl.nodes.map((n) => ({ ...n, position: positions.get(n.id) ?? n.position })),
    });
  };

  const handleConnect = useCallback(
    (conn: Connection) => {
      if (!dsl || !conn.source || !conn.target || conn.source === conn.target) return;
      const exists = dsl.edges.some((e) => e.source === conn.source && e.target === conn.target);
      if (exists) return;
      setRfEdges((eds) => addEdge({ ...conn, type: "workflowEdge" }, eds));
      commitDsl({
        ...dsl,
        edges: [...dsl.edges, { source: conn.source, target: conn.target }],
      });
    },
    [commitDsl, dsl, setRfEdges],
  );

  const handleNodeDragStop = useCallback(
    (_: unknown, node: Node<FlowNodeData>) => {
      if (!dsl) return;
      commitDsl({
        ...dsl,
        nodes: dsl.nodes.map((n) =>
          n.id === node.id ? { ...n, position: { x: Math.round(node.position.x), y: Math.round(node.position.y) } } : n,
        ),
      });
    },
    [commitDsl, dsl],
  );

  const handleAddNode = (type: WorkflowNodeType) => {
    if (!dsl) return;
    setShowAddNode(false);
    const id = `${type}_${Math.random().toString(36).slice(2, 6)}`;
    const maxX = dsl.nodes.reduce((acc, n) => Math.max(acc, n.position?.x ?? 0), 0);
    const newNode: WorkflowNodeSpec = {
      id,
      type,
      title: NODE_TYPE_LABELS[type],
      instruction: type === "agent" ? "执行该阶段任务" : "",
      query: type === "knowledge" ? "" : undefined,
      expression: type === "condition" ? "true" : undefined,
      review_prompt: type === "human_review" ? "请确认继续执行" : undefined,
      artifact_type: type === "output" ? "markdown" : undefined,
      position: { x: maxX + 250, y: 120 },
    };
    const nextEdges = selectedNodeId
      ? [...dsl.edges, { source: selectedNodeId, target: id }]
      : dsl.edges;
    commitDsl({ ...dsl, nodes: [...dsl.nodes, newNode], edges: nextEdges });
    setSelectedNodeId(id);
    setActiveTab("inspector");
  };

  const handleSaveDraft = async (): Promise<boolean> => {
    if (!dsl) return false;
    setBusy("save");
    setStatusMessage(null);
    try {
      await workflowsApi(session).updateDraft(workflowId, dsl);
      setDirty(false);
      setStatusMessage("草稿已保存");
      void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
      void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
      onWorkflowChanged?.();
      return true;
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "保存失败");
      return false;
    } finally {
      setBusy(null);
    }
  };

  const handlePublish = async () => {
    if (dirty && !(await handleSaveDraft())) return;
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

  const handleStartRun = async (triggerType: "test" | "manual") => {
    if (dirty && !(await handleSaveDraft())) return;
    setBusy(triggerType);
    setStatusMessage(null);
    try {
      const run = await workflowsApi(session).startRun(workflowId, {
        trigger_type: triggerType,
        version_id: triggerType === "manual" ? workflow?.published_version_id : null,
      });
      setActiveRunId(run.workflow_run_id);
      setStatusMessage(triggerType === "test" ? "试运行已触发" : "运行已启动");
      await refetchRuns();
      await refetchRunDetail();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : "启动失败");
    } finally {
      setBusy(null);
    }
  };

  const handleRespondReview = async (nodeId: string, approved: boolean) => {
    if (!resolvedRunId) return;
    setBusy("review");
    setStatusMessage(null);
    try {
      await workflowsApi(session).respondReview(resolvedRunId, nodeId, {
        approved,
        comment: reviewComment.trim() || (approved ? "确认通过" : "拒绝执行"),
      });
      setReviewComment("");
      setStatusMessage(approved ? "已批准继续执行" : "已拒绝并终止流程");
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
      const cron =
        schedPreset === "daily" ? "0 9 * * *" : schedPreset === "weekly" ? "0 17 * * 5" : schedCron.trim();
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
  const selectedRunNode = selectedNodeId ? nodeRunMap.get(selectedNodeId) ?? null : null;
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

  return (
    <aside
      data-testid="workflow-canvas-drawer"
      aria-label="流程画布与调试"
      className="flex h-full w-full shrink-0 flex-col border-l border-border bg-background lg:w-[min(54vw,660px)] xl:w-[min(52vw,760px)]"
    >
      {/* Top Header */}
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-sm font-semibold text-foreground">{dsl?.name || workflow?.name || "流程画布"}</h2>
            {workflow && (
              <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                {workflow.latest_version_num > 0 ? `v${workflow.latest_version_num}` : "草稿"}
              </span>
            )}
            {dirty && <span className="text-[11px] text-amber-600 dark:text-amber-400">未保存</span>}
          </div>
          {statusMessage && <p className="mt-0.5 truncate text-[11px] text-muted-foreground">{statusMessage}</p>}
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void handleStartRun("test")}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-muted disabled:opacity-50"
          >
            <FlaskConical className="size-3.5" /> 试运行
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void handleStartRun("manual")}
            className="inline-flex items-center gap-1 rounded-lg bg-neutral-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-neutral-800 disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900"
          >
            <Play className="size-3.5" /> 运行
          </button>
          <button
            type="button"
            disabled={busy !== null || !dirty}
            onClick={() => void handleSaveDraft()}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted disabled:opacity-40"
          >
            <Save className="size-3.5" /> 保存
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void handlePublish()}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted disabled:opacity-50"
          >
            <Upload className="size-3.5" /> 发布
          </button>
          <button
            type="button"
            aria-label="关闭流程画布"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      {/* Inline L3 Human Review Banner whenever the active run is paused awaiting approval */}
      {waitingNode && (
        <div
          data-testid="workflow-human-review-banner"
          className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs"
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
              onClick={() => void handleRespondReview(waitingNode.node_id, false)}
              className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs hover:bg-muted"
            >
              拒绝
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void handleRespondReview(waitingNode.node_id, true)}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700"
            >
              确认通过
            </button>
          </div>
        </div>
      )}

      {/* Canvas Toolbar */}
      <div className="flex items-center justify-between border-b border-border bg-muted/30 px-3 py-1.5 text-xs">
        <div className="flex items-center gap-1">
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowAddNode((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-foreground hover:bg-muted"
            >
              <Plus className="size-3.5" /> 添加节点
            </button>
            {showAddNode && (
              <div className="absolute left-0 top-full z-20 mt-1 grid w-44 grid-cols-1 gap-0.5 rounded-xl border border-border bg-background p-1 shadow-md">
                {(Object.keys(NODE_TYPE_LABELS) as WorkflowNodeType[]).map((t) => {
                  const Icon = nodeTypeIcon(t);
                  return (
                    <button
                      key={t}
                      type="button"
                      onClick={() => handleAddNode(t)}
                      className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-muted"
                    >
                      <Icon className="size-3.5 text-muted-foreground" />
                      {NODE_TYPE_LABELS[t]}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => void handleAutoLayout()}
            className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <LayoutGrid className="size-3.5" /> 自动布局
          </button>
          <button
            type="button"
            disabled={!undoStack.length}
            onClick={handleUndo}
            aria-label="撤销"
            className="rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <Undo2 className="size-3.5" />
          </button>
          <button
            type="button"
            disabled={!redoStack.length}
            onClick={handleRedo}
            aria-label="重做"
            className="rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <Redo2 className="size-3.5" />
          </button>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setActiveTab("inspector")}
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 ${
              activeTab === "inspector" ? "bg-muted font-medium text-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <SlidersHorizontal className="size-3" /> 详情
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("runs")}
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 ${
              activeTab === "runs" ? "bg-muted font-medium text-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <History className="size-3" /> 历史 ({runs.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("schedules")}
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 ${
              activeTab === "schedules" ? "bg-muted font-medium text-foreground" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <Clock className="size-3" /> 定时 ({schedules.length})
          </button>
        </div>
      </div>

      {/* Main Split: Top React Flow Canvas + Bottom Inspector/History/Schedule */}
      <div className="relative min-h-[280px] flex-1 bg-muted/20">
        {isLoading || !dsl ? (
          <div className="grid h-full place-items-center text-xs text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
          </div>
        ) : (
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            onNodesChange={onRfNodesChange}
            onEdgesChange={onRfEdgesChange}
            onConnect={handleConnect}
            onNodeDragStop={handleNodeDragStop}
            onNodeClick={(_, node) => {
              setSelectedNodeId(node.id);
              setActiveTab("inspector");
            }}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            colorMode={theme}
            fitView
            fitViewOptions={{ padding: 0.2, maxZoom: 1.05 }}
          >
            <Background gap={18} size={1} />
            <Controls showInteractive={false} />
          </ReactFlow>
        )}
      </div>

      {/* Bottom Secondary Panel (Inspector / Run History / Schedules) */}
      <div className="h-[240px] shrink-0 overflow-y-auto border-t border-border bg-background p-4 text-xs">
        {activeTab === "inspector" && (
          selectedSpec ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <div className="font-medium text-foreground">
                  节点配置 · {selectedSpec.title || selectedSpec.id} ({NODE_TYPE_LABELS[selectedSpec.type]})
                </div>
                {selectedRunNode?.status === "FAILED" && (
                  <button
                    type="button"
                    onClick={() => void handleResumeFailed(selectedSpec.id)}
                    className="inline-flex items-center gap-1 rounded-lg bg-destructive/10 px-2.5 py-1 text-destructive hover:bg-destructive/20"
                  >
                    <RotateCcw className="size-3" /> 重试该节点
                  </button>
                )}
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="text-muted-foreground">节点名称</span>
                  <input
                    type="text"
                    value={selectedSpec.title ?? ""}
                    onChange={(e) => updateSelectedNode({ title: e.target.value })}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                  />
                </label>
                {selectedSpec.type === "output" && (
                  <label className="space-y-1">
                    <span className="text-muted-foreground">输出格式</span>
                    <select
                      value={selectedSpec.artifact_type ?? "markdown"}
                      onChange={(e) => updateSelectedNode({ artifact_type: e.target.value })}
                      className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                    >
                      <option value="markdown">Markdown</option>
                      <option value="docx">Word (.docx)</option>
                      <option value="xlsx">Excel (.xlsx)</option>
                      <option value="json">JSON</option>
                      <option value="text">纯文本</option>
                    </select>
                  </label>
                )}
              </div>
              {(selectedSpec.type === "agent" || selectedSpec.type === "output") && (
                <label className="block space-y-1">
                  <span className="text-muted-foreground">任务说明</span>
                  <textarea
                    rows={2}
                    value={selectedSpec.instruction ?? ""}
                    onChange={(e) => updateSelectedNode({ instruction: e.target.value })}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                  />
                </label>
              )}
              {selectedSpec.type === "knowledge" && (
                <label className="block space-y-1">
                  <span className="text-muted-foreground">检索语句</span>
                  <input
                    type="text"
                    value={selectedSpec.query ?? ""}
                    onChange={(e) => updateSelectedNode({ query: e.target.value })}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                  />
                </label>
              )}
              {selectedSpec.type === "condition" && (
                <label className="block space-y-1">
                  <span className="text-muted-foreground">条件表达式（安全受限）</span>
                  <input
                    type="text"
                    value={selectedSpec.expression ?? ""}
                    onChange={(e) => updateSelectedNode({ expression: e.target.value })}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs"
                  />
                </label>
              )}
              {selectedSpec.type === "human_review" && (
                <label className="block space-y-1">
                  <span className="text-muted-foreground">确认提示</span>
                  <input
                    type="text"
                    value={selectedSpec.review_prompt ?? ""}
                    onChange={(e) => updateSelectedNode({ review_prompt: e.target.value })}
                    className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
                  />
                </label>
              )}
              {selectedRunNode && (
                <div className="rounded-xl border border-border bg-muted/30 p-3">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>最近一次运行状态：{workflowStatusMeta(selectedRunNode.status).label}</span>
                    {selectedRunNode.artifact_ids.length > 0 && (
                      <button
                        type="button"
                        onClick={() => void downloadFile(selectedRunNode.artifact_ids[0])}
                        className="inline-flex items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400"
                      >
                        <Download className="size-3" /> 下载成果文件
                      </button>
                    )}
                  </div>
                  {selectedRunNode.error_message && (
                    <p className="mt-1 text-destructive">{selectedRunNode.error_message}</p>
                  )}
                  {selectedRunNode.output_text && (
                    <p className="mt-1.5 whitespace-pre-wrap text-foreground/90">
                      {selectedRunNode.output_text.slice(0, 600)}
                    </p>
                  )}
                </div>
              )}
            </div>
          ) : (
            <div className="flex h-full flex-col items-center justify-center text-muted-foreground">
              点击画布中的任意节点查看或编辑其配置与运行结果
            </div>
          )
        )}

        {activeTab === "runs" && (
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
                    className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left transition-colors ${
                      resolvedRunId === r.workflow_run_id
                        ? "border-indigo-500/50 bg-indigo-500/5"
                        : "border-border hover:bg-muted/50"
                    }`}
                  >
                    <div>
                      <div className="font-medium text-foreground">
                        {r.trigger_type === "test" ? "试运行" : r.trigger_type === "schedule" ? "定时触发" : "手动运行"}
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
        )}

        {activeTab === "schedules" && (
          <div className="space-y-3">
            <form onSubmit={(e) => void handleCreateSchedule(e)} className="flex flex-wrap items-end gap-2 rounded-xl border border-border p-3">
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
              <label className="space-y-1">
                <span className="text-muted-foreground">周期</span>
                <select
                  value={schedPreset}
                  onChange={(e) => setSchedPreset(e.target.value as "daily" | "weekly" | "custom")}
                  className="rounded-lg border border-border bg-background px-2 py-1 text-xs"
                >
                  <option value="weekly">每周五 17:00</option>
                  <option value="daily">每日 09:00</option>
                  <option value="custom">自定义 Cron</option>
                </select>
              </label>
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
                className="rounded-lg bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900"
              >
                添加定时
              </button>
            </form>

            {schedules.map((sc) => (
              <div key={sc.schedule_id} className="flex items-center justify-between rounded-xl border border-border px-3 py-2">
                <div>
                  <div className="font-medium text-foreground">{sc.name}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {sc.cron_expr || sc.schedule_type} · {sc.timezone} · 状态：{sc.status === "active" ? "运行中" : sc.status === "paused" ? "已暂停" : "已撤销"}
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  {sc.status !== "revoked" && (
                    <button
                      type="button"
                      onClick={() =>
                        void workflowsApi(session)
                          .updateSchedule(sc.schedule_id, { status: sc.status === "active" ? "paused" : "active" })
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
                    onClick={() => void workflowsApi(session).deleteSchedule(sc.schedule_id).then(() => refetchSchedules())}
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
    </aside>
  );
}
