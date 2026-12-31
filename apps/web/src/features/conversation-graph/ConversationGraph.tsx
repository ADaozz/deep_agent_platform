"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useStore,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  ChevronDown,
  ChevronUp,
  FoldVertical,
  GitBranch,
  Layers,
  Loader2,
  LocateFixed,
  Maximize2,
  Minus,
  Plus,
  RefreshCw,
  Search,
  UnfoldVertical,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { WorkflowCanvasBackground } from "@/features/workflows/WorkflowCanvasBackground";
import {
  fetchConversation,
  fetchGraph,
  forkBranch,
  updateBranch,
  type AuthSession,
  type BranchItem,
  type GraphMessage,
} from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { BranchNameDialog } from "./BranchNameDialog";
import { GraphInspector } from "./GraphInspector";
import {
  GraphInteractionContext,
  graphEdgeTypes,
  graphNodeTypes,
} from "./GraphNodes";
import {
  endpointNodeId,
  layoutConversationGraph,
  type ConversationGraphNodeData,
  type GraphViewMode,
  type LayoutGraphOptions,
  type LayoutGraphResult,
} from "./graphModel";

export async function layoutGraph(
  messages: GraphMessage[],
  branches: BranchItem[],
  current: string,
  options?: LayoutGraphOptions,
): Promise<LayoutGraphResult> {
  return layoutConversationGraph(messages, branches, current, options);
}

export interface ConversationGraphProps extends ModalComponentProps<string> {
  session: AuthSession;
  branches: BranchItem[];
  current: string;
  conversation: string;
  waiting?: ReadonlySet<string>;
  running?: ReadonlySet<string>;
  initialMode?: GraphViewMode;
}

const EMPTY_SET: ReadonlySet<string> = new Set();

function ZoomReadout() {
  const pct = useStore((s) => Math.round((s.transform[2] || 1) * 100));
  return <span className="min-w-[3ch] text-center text-[11px] tabular-nums text-muted-foreground">{pct}%</span>;
}

function ConversationGraphInner({
  session,
  branches: initialBranches,
  current,
  conversation,
  waiting = EMPTY_SET,
  running = EMPTY_SET,
  initialMode,
  resolve,
  dismiss,
}: ConversationGraphProps) {
  const { theme } = useTheme();
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const rf = useReactFlow<Node<ConversationGraphNodeData>>();
  const canvasWrapRef = useRef<HTMLDivElement | null>(null);

  const [mode, setMode] = useState<GraphViewMode>(
    initialMode ?? (initialBranches.length > 1 ? "overview" : "detail"),
  );
  const modeAutoAdjustedRef = useRef(Boolean(initialMode));
  const [expandedSegmentIds, setExpandedSegmentIds] = useState<Set<string>>(() => new Set());
  const [searchQuery, setSearchQuery] = useState("");
  const [matchIndex, setMatchIndex] = useState(0);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => endpointNodeId(current));
  const [busyAction, setBusyAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // Live branches query keeps graph in sync after rename/archive/restore/fork.
  const { data: liveBranches = initialBranches } = useQuery({
    queryKey: ["conversation-detail", session.tenantId, session.principalId, conversation],
    queryFn: () => fetchConversation(session, conversation),
    select: detail => detail?.branches ?? [],
    staleTime: 10_000,
    refetchOnWindowFocus: false,
  });

  // Abortable async graph query prevents stale cross-conversation overwrites.
  const {
    data: rawMessages,
    isPending: loadingMessages,
    isError: loadError,
    refetch: refetchGraph,
  } = useQuery({
    queryKey: ["graph", session.tenantId, conversation],
    queryFn: ({ signal }) => fetchGraph(session, conversation, signal),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });

  // Auto-select overview for long single-branch sessions on first data load unless caller/user chose explicitly.
  useEffect(() => {
    if (modeAutoAdjustedRef.current || !rawMessages) return;
    modeAutoAdjustedRef.current = true;
    if (liveBranches.length > 1 || rawMessages.length > 12) {
      setMode("overview");
    } else {
      setMode("detail");
    }
  }, [rawMessages, liveBranches.length]);

  // Sequence-guarded async ELK layout prevents stale layout race conditions.
  const [layoutResult, setLayoutResult] = useState<LayoutGraphResult | null>(null);
  const [layoutPending, setLayoutPending] = useState(false);
  const layoutSeqRef = useRef(0);
  const lastFitKeyRef = useRef("");

  useEffect(() => {
    if (!rawMessages) return;
    const seq = ++layoutSeqRef.current;
    let cancelled = false;
    setLayoutPending(true);

    void layoutConversationGraph(rawMessages, liveBranches, current, {
      mode,
      expandedSegmentIds,
      searchQuery,
      waitingBranchIds: waiting,
      runningBranchIds: running,
      theme,
    })
      .then((res) => {
        if (cancelled || seq !== layoutSeqRef.current) return;
        setLayoutResult(res);
        setLayoutPending(false);
      })
      .catch(() => {
        if (cancelled || seq !== layoutSeqRef.current) return;
        setLayoutPending(false);
      });

    return () => {
      cancelled = true;
    };
  }, [rawMessages, liveBranches, current, mode, expandedSegmentIds, searchQuery, waiting, running, theme]);

  // Reset search match index when query or matches change.
  const matchingNodeIds = layoutResult?.matchingNodeIds ?? [];
  const safeMatchIndex = matchingNodeIds.length > 0 ? matchIndex % matchingNodeIds.length : 0;
  const activeSearchMatchId = matchingNodeIds.length > 0 ? matchingNodeIds[safeMatchIndex] : null;

  useEffect(() => {
    setMatchIndex(0);
  }, [searchQuery]);

  // Fit viewport cleanly when conversation or view mode initializes (including mobile dimensions).
  useEffect(() => {
    if (!layoutResult || layoutResult.nodes.length === 0) return;
    const fitKey = `${conversation}:${mode}`;
    if (lastFitKeyRef.current === fitKey) return;
    lastFitKeyRef.current = fitKey;
    const timer = window.setTimeout(() => {
      void rf.fitView({ padding: 0.18, maxZoom: 1.08, duration: 240 });
    }, 90);
    return () => window.clearTimeout(timer);
  }, [conversation, mode, layoutResult, rf]);

  // Keep selected node valid if layout changes (e.g. collapsed into segment or mode switched).
  const selectedNode = useMemo(() => {
    if (!layoutResult || !selectedNodeId) return null;
    return layoutResult.nodes.find((n) => n.id === selectedNodeId) ?? null;
  }, [layoutResult, selectedNodeId]);

  const selectedSegment = useMemo(() => {
    if (!layoutResult || !selectedNode || selectedNode.data.kind !== "segment") return null;
    return layoutResult.segments.get(selectedNode.data.segmentId) ?? null;
  }, [layoutResult, selectedNode]);

  const focusNodeById = useCallback(
    (targetId: string) => {
      if (!layoutResult) return;
      const direct = layoutResult.nodes.find((n) => n.id === targetId);
      if (direct) {
        setSelectedNodeId(direct.id);
        void rf.fitView({ nodes: [{ id: direct.id }], padding: 0.65, maxZoom: 1.15, duration: 280 });
        return;
      }
      // If target message is currently inside a collapsed segment, expand that segment first!
      for (const seg of layoutResult.segments.values()) {
        if (seg.messageIds.includes(targetId)) {
          setExpandedSegmentIds((prev) => {
            const next = new Set(prev);
            next.add(seg.id);
            return next;
          });
          setSelectedNodeId(targetId);
          return;
        }
      }
    },
    [layoutResult, rf],
  );

  // Pan to newly focused node after segment expansion makes it appear.
  const pendingFocusRef = useRef<string | null>(null);
  const handleFocusNode = useCallback(
    (targetId: string) => {
      if (layoutResult?.nodes.some((n) => n.id === targetId)) {
        focusNodeById(targetId);
      } else {
        pendingFocusRef.current = targetId;
        focusNodeById(targetId);
      }
    },
    [layoutResult, focusNodeById],
  );

  useEffect(() => {
    const target = pendingFocusRef.current;
    if (!target || !layoutResult) return;
    if (layoutResult.nodes.some((n) => n.id === target)) {
      pendingFocusRef.current = null;
      void rf.fitView({ nodes: [{ id: target }], padding: 0.65, maxZoom: 1.15, duration: 280 });
    }
  }, [layoutResult, rf]);

  const handleLocateCurrentBranch = useCallback(() => {
    if (!layoutResult) return;
    const epId = endpointNodeId(current);
    const activeNodes = layoutResult.nodes.filter(
      (n) =>
        n.id === epId ||
        (n.data.kind === "message" && n.data.isActivePath) ||
        (n.data.kind === "segment" && n.data.isActivePath),
    );
    setSelectedNodeId(epId);
    if (activeNodes.length > 0) {
      void rf.fitView({
        nodes: activeNodes.map((n) => ({ id: n.id })),
        padding: 0.24,
        maxZoom: 1.12,
        duration: 300,
      });
    } else {
      void rf.fitView({ padding: 0.18, maxZoom: 1.08, duration: 260 });
    }
  }, [layoutResult, current, rf]);

  const handleExpandSegment = useCallback((segmentId: string) => {
    setExpandedSegmentIds((prev) => {
      const next = new Set(prev);
      next.add(segmentId);
      return next;
    });
    setSelectedNodeId((prev) => (prev === segmentId ? null : prev));
  }, []);

  const handleExpandAllSegments = useCallback(() => {
    if (!layoutResult) return;
    setExpandedSegmentIds((prev) => {
      const next = new Set(prev);
      for (const id of layoutResult.segments.keys()) next.add(id);
      return next;
    });
  }, [layoutResult]);

  const handleCollapseAllSegments = useCallback(() => {
    setExpandedSegmentIds(new Set());
  }, []);

  const jumpToSearchMatch = useCallback(
    (delta: number) => {
      if (matchingNodeIds.length === 0) return;
      const nextIdx = (safeMatchIndex + delta + matchingNodeIds.length) % matchingNodeIds.length;
      setMatchIndex(nextIdx);
      const targetId = matchingNodeIds[nextIdx];
      if (targetId) {
        setSelectedNodeId(targetId);
        void rf.fitView({ nodes: [{ id: targetId }], padding: 0.65, maxZoom: 1.15, duration: 260 });
      }
    },
    [matchingNodeIds, safeMatchIndex, rf],
  );

  const handleForkFromNode = useCallback(
    async (branchId: string, nodeId: string) => {
      if (busyAction) return;
      const chosenName = await modal.open(BranchNameDialog, { initialName: "", action: "创建分支", allowEmpty: true });
      if (chosenName === null) return;
      setBusyAction(true);
      setActionError(null);
      try {
        const created = await forkBranch(session, branchId, nodeId, chosenName);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["conversation-detail", session.tenantId, session.principalId, conversation] }),
          queryClient.invalidateQueries({ queryKey: ["graph", session.tenantId, conversation] }),
        ]);
        resolve(created.branch_id);
      } catch {
        setActionError("未能从此节点创建分支，请检查分支权限或运行状态。");
      } finally {
        setBusyAction(false);
      }
    },
    [busyAction, modal, session, queryClient, conversation, resolve],
  );

  const handleRenameBranch = useCallback(
    async (branch: BranchItem) => {
      if (busyAction) return;
      const nextName = await modal.open(BranchNameDialog, { initialName: branch.name, action: "保存" });
      if (!nextName || nextName === branch.name) return;
      setBusyAction(true);
      setActionError(null);
      try {
        await updateBranch(session, branch.branch_id, { name: nextName });
        await queryClient.invalidateQueries({ queryKey: ["conversation-detail", session.tenantId, session.principalId, conversation] });
      } catch {
        setActionError("未能重命名分支，请稍后重试。");
      } finally {
        setBusyAction(false);
      }
    },
    [busyAction, modal, session, queryClient, conversation],
  );

  const handleToggleArchiveBranch = useCallback(
    async (branch: BranchItem) => {
      if (busyAction) return;
      setBusyAction(true);
      setActionError(null);
      try {
        await updateBranch(session, branch.branch_id, { archived: !branch.archived });
        await queryClient.invalidateQueries({ queryKey: ["conversation-detail", session.tenantId, session.principalId, conversation] });
      } catch {
        setActionError(
          !branch.archived ? "未能归档，请检查该分支是否有未结束的任务。" : "未能恢复分支，请稍后重试。",
        );
      } finally {
        setBusyAction(false);
      }
    },
    [busyAction, session, queryClient, conversation],
  );

  const interactionCtx = useMemo(
    () => ({
      selectedNodeId,
      activeSearchMatchId,
      onExpandSegment: handleExpandSegment,
    }),
    [selectedNodeId, activeSearchMatchId, handleExpandSegment],
  );

  const totalMessages = rawMessages?.length ?? 0;
  const totalCollapsed = layoutResult?.totalCollapsedSegments ?? 0;

  return (
    <div
      data-testid="conversation-graph-canvas"
      className="flex h-full min-h-0 w-full flex-col overflow-hidden bg-background text-foreground"
    >
      {/* Slim Responsive Top Control Bar (2 clean rows on mobile, 1 row on desktop) */}
      <header className="flex shrink-0 flex-col gap-2 border-b border-border/75 bg-background/95 px-3 py-2.5 sm:px-4 md:flex-row md:items-center md:justify-between">
        {/* Row 1 on mobile: Brand title + mobile-only quick locate & close */}
        <div className="flex min-w-0 items-center justify-between gap-2 md:justify-start md:gap-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-violet-500/12 text-violet-600 dark:bg-violet-400/15 dark:text-violet-300">
              <GitBranch className="size-4" />
            </span>
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold leading-tight text-foreground">对话图谱</h2>
              <p className="text-[11px] tabular-nums text-muted-foreground">
                {liveBranches.length} 个分支 · {totalMessages} 条消息
              </p>
            </div>
          </div>

          {/* Desktop Mode Switcher sits right beside title */}
          <div
            role="tablist"
            aria-label="图谱视图模式"
            className="ml-1 hidden items-center rounded-lg border border-border/75 bg-muted/60 p-0.5 text-xs md:inline-flex"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === "overview"}
              data-testid="graph-mode-overview"
              onClick={() => {
                modeAutoAdjustedRef.current = true;
                setMode("overview");
              }}
              className={cn(
                "cursor-pointer rounded-md px-2.5 py-1 font-medium transition-colors",
                mode === "overview"
                  ? "bg-background text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              分支概览
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "detail"}
              data-testid="graph-mode-detail"
              onClick={() => {
                modeAutoAdjustedRef.current = true;
                setMode("detail");
              }}
              className={cn(
                "cursor-pointer rounded-md px-2.5 py-1 font-medium transition-colors",
                mode === "detail"
                  ? "bg-background text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              消息详情
            </button>
          </div>

          {/* Mobile Row 1 right actions: Locate + Close always top-right */}
          <div className="flex shrink-0 items-center gap-1 md:hidden">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="定位当前分支"
              onClick={handleLocateCurrentBranch}
              className="size-8 rounded-lg text-muted-foreground hover:text-foreground"
            >
              <LocateFixed className="size-4" />
            </Button>
            <button
              type="button"
              aria-label="关闭对话图谱"
              onClick={dismiss}
              className="inline-flex size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <X className="size-4" />
            </button>
          </div>
        </div>

        {/* Row 2 on mobile / Right cluster on desktop: Mobile Mode Switcher + Search + Desktop Actions */}
        <div className="flex min-w-0 items-center gap-1.5 md:justify-end">
          <div
            role="tablist"
            aria-label="图谱视图模式（移动端）"
            className="inline-flex shrink-0 items-center rounded-lg border border-border/75 bg-muted/60 p-0.5 text-xs md:hidden"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === "overview"}
              onClick={() => {
                modeAutoAdjustedRef.current = true;
                setMode("overview");
              }}
              className={cn(
                "cursor-pointer rounded-md px-2 py-1 font-medium transition-colors",
                mode === "overview"
                  ? "bg-background text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              概览
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "detail"}
              onClick={() => {
                modeAutoAdjustedRef.current = true;
                setMode("detail");
              }}
              className={cn(
                "cursor-pointer rounded-md px-2 py-1 font-medium transition-colors",
                mode === "detail"
                  ? "bg-background text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              详情
            </button>
          </div>

          <div className="relative flex min-w-0 flex-1 items-center md:w-56 md:flex-initial">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-2.5 size-3.5 text-muted-foreground/75"
            />
            <input
              type="search"
              data-testid="graph-search-input"
              aria-label="搜索分支或消息"
              placeholder="搜索分支或消息…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  jumpToSearchMatch(e.shiftKey ? -1 : 1);
                }
              }}
              className="h-8 w-full rounded-lg border border-border/80 bg-muted/40 pr-16 pl-8 text-xs text-foreground placeholder:text-muted-foreground/70 focus:border-violet-500/50 focus:bg-background focus:outline-none"
            />
            {searchQuery && (
              <div className="absolute right-1 flex items-center gap-0.5">
                <span className="px-1 text-[10.5px] tabular-nums text-muted-foreground">
                  {matchingNodeIds.length > 0 ? `${safeMatchIndex + 1}/${matchingNodeIds.length}` : "0"}
                </span>
                {matchingNodeIds.length > 1 && (
                  <>
                    <button
                      type="button"
                      aria-label="上一个匹配"
                      onClick={() => jumpToSearchMatch(-1)}
                      className="cursor-pointer rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <ChevronUp className="size-3" />
                    </button>
                    <button
                      type="button"
                      aria-label="下一个匹配"
                      onClick={() => jumpToSearchMatch(1)}
                      className="cursor-pointer rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <ChevronDown className="size-3" />
                    </button>
                  </>
                )}
                <button
                  type="button"
                  aria-label="清空搜索"
                  onClick={() => setSearchQuery("")}
                  className="cursor-pointer rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <X className="size-3" />
                </button>
              </div>
            )}
          </div>

          <Button
            type="button"
            variant="ghost"
            size="sm"
            data-testid="graph-locate-current-btn"
            onClick={handleLocateCurrentBranch}
            className="hidden h-8 gap-1.5 rounded-lg px-2.5 text-xs text-muted-foreground hover:text-foreground md:inline-flex"
          >
            <LocateFixed className="size-3.5" />
            <span>定位当前分支</span>
          </Button>

          {totalCollapsed > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="graph-expand-all-btn"
              onClick={handleExpandAllSegments}
              className="hidden h-8 gap-1 rounded-lg px-2 text-xs text-muted-foreground hover:text-foreground lg:inline-flex"
            >
              <UnfoldVertical className="size-3.5" />
              展开折叠
            </Button>
          )}
          {expandedSegmentIds.size > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="graph-collapse-all-btn"
              onClick={handleCollapseAllSegments}
              className="hidden h-8 gap-1 rounded-lg px-2 text-xs text-muted-foreground hover:text-foreground lg:inline-flex"
            >
              <FoldVertical className="size-3.5" />
              恢复折叠
            </Button>
          )}

          <button
            type="button"
            aria-label="关闭对话图谱"
            data-testid="graph-close-btn"
            onClick={dismiss}
            className="ml-0.5 hidden size-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground md:inline-flex"
          >
            <X className="size-4" />
          </button>
        </div>
      </header>

      {/* Main Split Canvas + Preview Inspector */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden md:flex-row">
        <div
          ref={canvasWrapRef}
          className="relative min-h-0 flex-1 overflow-hidden bg-[var(--wf-canvas-bg)]"
        >
          {/* SVG marker definitions for directional cross-branch reference edges */}
          <svg aria-hidden="true" className="pointer-events-none absolute h-0 w-0">
            <defs>
              <marker
                id="conv-graph-ref-arrow"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path
                  d="M 1 1.5 L 8.5 5 L 1 8.5 z"
                  fill={theme === "dark" ? "#818cf8" : "#6366f1"}
                />
              </marker>
            </defs>
          </svg>

          {loadError ? (
            <div className="flex size-full flex-col items-center justify-center gap-3 p-6 text-center">
              <p className="text-sm font-medium text-foreground">无法加载对话图谱</p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="gap-1.5 rounded-full"
                onClick={() => void refetchGraph()}
              >
                <RefreshCw className="size-3.5" />
                重新加载
              </Button>
            </div>
          ) : !layoutResult && loadingMessages ? (
            <div className="flex size-full items-center justify-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              正在构建对话演化地图…
            </div>
          ) : layoutResult ? (
            <GraphInteractionContext.Provider value={interactionCtx}>
              <ReactFlow
                nodes={layoutResult.nodes}
                edges={layoutResult.edges}
                nodeTypes={graphNodeTypes}
                edgeTypes={graphEdgeTypes}
                colorMode={theme}
                proOptions={{ hideAttribution: true }}
                minZoom={0.2}
                maxZoom={1.8}
                nodesDraggable={false}
                nodesConnectable={false}
                elementsSelectable
                onNodeClick={(_, node) => {
                  setActionError(null);
                  setSelectedNodeId(node.id);
                }}
                onPaneClick={() => setSelectedNodeId(null)}
              >
                <WorkflowCanvasBackground containerRef={canvasWrapRef} />

                {/* Floating Zoom & Fit Toolbar (Localized Chinese) */}
                <div
                  data-wf-canvas-overlay="true"
                  className="pointer-events-auto absolute right-3 bottom-3 z-10 flex items-center gap-0.5 rounded-xl border border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] p-1 shadow-sm backdrop-blur-md"
                >
                  <button
                    type="button"
                    aria-label="缩小画布"
                    title="缩小"
                    onClick={() => void rf.zoomOut({ duration: 180 })}
                    className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-foreground/80 transition-colors hover:bg-foreground/10 hover:text-foreground"
                  >
                    <Minus className="size-3.5" />
                  </button>
                  <ZoomReadout />
                  <button
                    type="button"
                    aria-label="放大画布"
                    title="放大"
                    onClick={() => void rf.zoomIn({ duration: 180 })}
                    className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-foreground/80 transition-colors hover:bg-foreground/10 hover:text-foreground"
                  >
                    <Plus className="size-3.5" />
                  </button>
                  <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-border/70" />
                  <button
                    type="button"
                    aria-label="适配画布"
                    title="适配画布"
                    data-testid="graph-fit-view-btn"
                    onClick={() => void rf.fitView({ padding: 0.18, maxZoom: 1.08, duration: 240 })}
                    className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-foreground/80 transition-colors hover:bg-foreground/10 hover:text-foreground"
                  >
                    <Maximize2 className="size-3.5" />
                  </button>
                </div>

                {/* Compact Legend Pill */}
                <div
                  data-wf-canvas-overlay="true"
                  className="pointer-events-none absolute bottom-3 left-3 z-10 hidden items-center gap-3 rounded-xl border border-[var(--wf-floating-panel-border)] bg-[var(--wf-floating-panel-bg)] px-3 py-1.5 text-[11px] text-muted-foreground backdrop-blur-md sm:flex"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-[2px] w-3.5 rounded-full bg-violet-500 dark:bg-violet-400" />
                    当前路径
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-[2px] w-3.5 rounded-full bg-muted-foreground/45" />
                    主父边
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-0 w-3.5 border-t-[1.5px] border-dashed border-indigo-500 dark:border-indigo-400" />
                    跨分支引用
                  </span>
                  {totalCollapsed > 0 && (
                    <span className="inline-flex items-center gap-1 text-foreground/75">
                      <Layers className="size-3" />
                      {totalCollapsed} 处折叠
                    </span>
                  )}
                </div>
              </ReactFlow>
            </GraphInteractionContext.Provider>
          ) : null}

          {layoutPending && layoutResult && (
            <div className="pointer-events-none absolute top-3 left-3 z-10 inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-background/85 px-2.5 py-1 text-[11px] text-muted-foreground backdrop-blur-md">
              <Loader2 className="size-3 animate-spin" />
              更新布局…
            </div>
          )}
        </div>

        {/* Right Preview & Explicit Switch Panel (Desktop right / Mobile bottom sheet) */}
        {layoutResult && selectedNode && (
          <GraphInspector
            session={session}
            dag={layoutResult.dag}
            selectedData={selectedNode.data}
            selectedSegment={selectedSegment}
            busyAction={busyAction}
            actionError={actionError}
            onClose={() => setSelectedNodeId(null)}
            onSwitchBranch={(branchId) => resolve(branchId)}
            onFocusNode={handleFocusNode}
            onExpandSegment={handleExpandSegment}
            onForkFromNode={handleForkFromNode}
            onRenameBranch={handleRenameBranch}
            onToggleArchiveBranch={handleToggleArchiveBranch}
          />
        )}
      </div>
    </div>
  );
}

export default function ConversationGraph(props: ConversationGraphProps) {
  return (
    <ReactFlowProvider>
      <ConversationGraphInner {...props} />
    </ReactFlowProvider>
  );
}
