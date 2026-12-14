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

export function FitWorkflow({ layoutKey }: { layoutKey: string }) {
  const flow = useReactFlow();
  const ready = useNodesInitialized();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const previous = useRef({ layoutKey: "", width: 0, height: 0 });
  useEffect(() => {
    if (!ready || !width || !height) return;
    const timer = window.setTimeout(() => {
      const last = previous.current;
      if (last.layoutKey === layoutKey && width === last.width && height === last.height) return;
      previous.current = { layoutKey, width, height };
      const nodes = flow.getNodes();
      const bounds = flow.getNodesBounds(nodes);
      const { x, y, zoom } = flow.getViewport();
      const left = bounds.x * zoom + x;
      const top = bounds.y * zoom + y;
      const fits =
        left >= 8 && top >= 50 && left + bounds.width * zoom <= width - 8 && top + bounds.height * zoom <= height - 40;
      if (last.layoutKey !== layoutKey || !fits) {
        void flow.fitView({ padding: { top: "60px", bottom: "54px", left: "24px", right: "24px" }, maxZoom: 1.05 });
      }
    }, 160);
    return () => window.clearTimeout(timer);
  }, [width, height, ready, flow, layoutKey]);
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
          const sx = source.position.x + (source.measured?.width ?? 228);
          const sy = source.position.y + (source.measured?.height ?? 62) / 2;
          const tx = target.position.x;
          const ty = target.position.y + (target.measured?.height ?? 62) / 2;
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
          return (
            <g
              key={node.id}
              transform={`translate(${node.position.x} ${node.position.y})`}
              onDoubleClick={() =>
                void flow.setCenter(node.position.x + 114, node.position.y + 31, { zoom: 1, duration: 160 })
              }
            >
              <title>{label}</title>
              <rect
                width={228}
                height={62}
                rx={12}
                className="fill-background"
                stroke={color}
                strokeWidth={node.selected ? 12 : 6}
              />
              <rect x={5} y={5} width={14} height={52} rx={6} fill={color} />
              <text
                x={121}
                y={31}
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
