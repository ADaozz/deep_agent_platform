import { useEffect, useRef } from "react";
import {
  getBezierPath,
  Panel,
  useViewport,
  useNodes,
  useEdges,
  Position,
  useNodesInitialized,
  useReactFlow,
  useStore,
} from "@xyflow/react";
import type { WorkflowNodeSpec } from "@/lib/api";

export function FitWorkflow({
  layoutKey,
  modeKey = "",
  leftInset = 0,
  rightInset = 0,
}: {
  layoutKey: string;
  modeKey?: string;
  leftInset?: number;
  rightInset?: number;
}) {
  const flow = useReactFlow();
  const ready = useNodesInitialized();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const previous = useRef({ layoutKey: "", modeKey: "" });
  useEffect(() => {
    if (!ready || !width || !height) return;
    const last = previous.current;
    const layoutChanged = last.layoutKey !== layoutKey;
    const modeChanged = last.modeKey !== "" && last.modeKey !== modeKey;
    if (!layoutChanged && !modeChanged) return;

    const timer = window.setTimeout(() => {
      previous.current = { layoutKey, modeKey };
      const nodes = flow.getNodes();
      if (!nodes.length) return;
      const bounds = flow.getNodesBounds(nodes);
      const { x, y, zoom } = flow.getViewport();
      const left = bounds.x * zoom + x;
      const top = bounds.y * zoom + y;
      const maxInset = Math.max(0, Math.floor(width - 160));
      const clampedLeft = Math.min(Math.max(0, leftInset), maxInset);
      const clampedRight = Math.min(Math.max(0, rightInset), Math.max(0, maxInset - clampedLeft));
      const safeLeft = clampedLeft + 8;
      const safeRight = clampedRight + 8;
      const fits =
        left >= safeLeft &&
        top >= 50 &&
        left + bounds.width * zoom <= width - safeRight &&
        top + bounds.height * zoom <= height - 40;
      if (layoutChanged || (modeChanged && (!fits || zoom < 0.5))) {
        const padLeft = Math.min(clampedLeft + 24, Math.max(24, Math.floor(width - 140)));
        const padRight = Math.min(clampedRight + 24, Math.max(24, Math.floor(width - padLeft - 120)));
        void flow.fitView({
          padding: { top: "60px", bottom: "54px", left: `${padLeft}px`, right: `${padRight}px` },
          maxZoom: 1.05,
          duration: layoutChanged && last.layoutKey === "" ? 0 : 200,
        });
      }
    }, 160);
    return () => window.clearTimeout(timer);
  }, [width, height, ready, flow, layoutKey, modeKey, leftInset, rightInset]);
  return null;
}

// Keep the graph readable even when most of the viewport is empty.
export function WorkflowOverview({ colors }: { colors: Record<string, string> }) {
  const flow = useReactFlow();
  const nodes = useNodes();
  const edges = useEdges();
  const { x, y, zoom } = useViewport();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const bounds = flow.getNodesBounds(nodes);
  if (!bounds.width || !bounds.height) return null;
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const pan = (event: React.PointerEvent<SVGSVGElement>) => {
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix) return;
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    void flow.setCenter(point.x, point.y, { zoom });
  };
  return (
    <Panel
      position="bottom-right"
      className="react-flow__minimap select-none overflow-hidden rounded-xl border border-border !bg-background/95 shadow-sm"
    >
      <svg
        role="img"
        aria-label="工作流概览"
        className="block touch-none select-none cursor-crosshair"
        width={Math.min(310, width * 0.65)}
        height={Math.min(164, height * 0.28, Math.max(80, (310 * bounds.height) / bounds.width))}
        viewBox={`${bounds.x - 30} ${bounds.y - 30} ${bounds.width + 60} ${bounds.height + 60}`}
        onPointerDown={(event) => {
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
          pan(event);
        }}
        onPointerMove={(event) => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) {
            event.preventDefault();
            pan(event);
          }
        }}
      >
        {edges.map((edge) => {
          const source = byId.get(edge.source);
          const target = byId.get(edge.target);
          if (!source || !target) return null;
          const isLoopBack = (edge.data as { edgeKind?: string } | undefined)?.edgeKind === "loop_back";
          const sw = source.measured?.width ?? 264;
          const sh = source.measured?.height ?? 108;
          const th = target.measured?.height ?? 108;
          const sx = source.position.x + sw;
          const sy = source.position.y + sh / 2;
          const tx = target.position.x;
          const ty = target.position.y + th / 2;
          const [path] = getBezierPath({
            sourceX: sx,
            sourceY: sy,
            targetX: tx,
            targetY: ty,
            sourcePosition: Position.Right,
            targetPosition: Position.Left,
          });
          return (
            <path
              key={edge.id}
              d={path}
              fill="none"
              stroke={isLoopBack ? "#8b5cf6" : "currentColor"}
              strokeWidth={4}
              strokeLinecap="round"
              strokeDasharray={isLoopBack ? "14 10" : undefined}
              className={isLoopBack ? "opacity-75" : "text-muted-foreground/55"}
            />
          );
        })}
        {nodes.map((node) => {
          const spec = node.data.spec as WorkflowNodeSpec;
          const label = spec.title || spec.id;
          const color = colors[spec.type] ?? "#6366f1";
          const nw = node.measured?.width ?? 264;
          const nh = node.measured?.height ?? 108;
          return (
            <g
              key={node.id}
              transform={`translate(${node.position.x} ${node.position.y})`}
              onDoubleClick={() =>
                void flow.setCenter(node.position.x + nw / 2, node.position.y + nh / 2, { zoom: 1, duration: 160 })
              }
            >
              <title>{label}</title>
              <rect
                width={nw}
                height={nh}
                rx={16}
                className="fill-background"
                stroke={color}
                strokeWidth={node.selected ? 12 : 6}
              />
              <rect x={6} y={8} width={14} height={Math.max(24, nh - 16)} rx={6} fill={color} />
              <text
                x={nw / 2 + 6}
                y={nh / 2}
                dominantBaseline="central"
                textAnchor="middle"
                fontSize={34}
                className="pointer-events-none select-none fill-foreground"
              >
                {label.length > 5 ? label.slice(0, 4) + "…" : label}
              </text>
            </g>
          );
        })}
        <rect
          data-testid="workflow-minimap-viewport"
          x={-x / zoom}
          y={-y / zoom}
          width={width / zoom}
          height={height / zoom}
          rx={12}
          strokeWidth={1.75}
          vectorEffect="non-scaling-stroke"
          className="pointer-events-none fill-indigo-500/20 stroke-indigo-500/80 dark:fill-indigo-400/25 dark:stroke-indigo-400/85"
        />
      </svg>
    </Panel>
  );
}
