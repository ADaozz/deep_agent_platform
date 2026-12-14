import { useViewport, type Node, type NodePositionChange, type XYPosition } from "@xyflow/react";

type Axis = "x" | "y";
export type Guide = { axis: Axis; coordinate: number; from: number; to: number; snapped: boolean };
const PREVIEW_PX = 12;
const SNAP_PX = 6;
const size = (node: Node, axis: Axis) => (axis === "x" ? (node.measured?.width ?? 228) : (node.measured?.height ?? 62));

// React Flow supplies unsnapped positions, including the final pointer-up change.
// Use one correction for a selection so dragging never changes its internal spacing.
export function alignDrag(nodes: Node[], changes: NodePositionChange[], zoom: number | null) {
  const positions = new Map<string, XYPosition>();
  for (const change of changes) if (change.position) positions.set(change.id, change.position);
  const moving = nodes.find((node) => positions.has(node.id));
  const guides: Guide[] = [];
  if (!moving || zoom === null) return { positions, guides };
  const origin = positions.get(moving.id)!;
  const delta = { x: 0, y: 0 };
  for (const axis of ["x", "y"] as const) {
    const other = axis === "x" ? "y" : "x";
    let best = Infinity;
    let guide: Guide | undefined;
    for (const target of nodes) {
      if (positions.has(target.id) || target.hidden) continue;
      // Prefer the centre when both cards have identical dimensions.
      for (const anchor of [0.5, 0, 1]) {
        const coordinate = target.position[axis] + size(target, axis) * anchor;
        // Subtract sizes first so equal widths never break a tie through rounding.
        const diff = target.position[axis] - origin[axis] + (size(target, axis) - size(moving, axis)) * anchor;
        const distance = Math.abs(diff) * zoom;
        if (distance > PREVIEW_PX || distance > best) continue;
        const from = Math.min(origin[other], target.position[other]);
        const to = Math.max(origin[other] + size(moving, other), target.position[other] + size(target, other));
        if (guide && distance === best) {
          if (guide.coordinate === coordinate) {
            guide.from = Math.min(guide.from, from);
            guide.to = Math.max(guide.to, to);
          }
          continue;
        }
        best = distance;
        const snapped = distance <= SNAP_PX;
        delta[axis] = snapped ? diff : 0;
        guide = { axis, coordinate, from, to, snapped };
      }
    }
    if (guide) guides.push(guide);
  }
  for (const [id, point] of positions) positions.set(id, { x: point.x + delta.x, y: point.y + delta.y });
  return { positions, guides };
}

export function AlignmentGuides({ guides }: { guides: Guide[] }) {
  const { x, y, zoom } = useViewport();
  return (
    <svg
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 z-[4] size-full overflow-hidden text-indigo-500 dark:text-indigo-400"
    >
      {guides.map(({ axis, coordinate, from, to, snapped }) => {
        const vertical = axis === "x";
        const offset = vertical ? y : x;
        const at = (vertical ? x : y) + coordinate * zoom;
        const start = offset + from * zoom - 14;
        const end = offset + to * zoom + 14;
        return (
          <g key={axis} data-alignment={axis} data-snapped={snapped} opacity={snapped ? 1 : 0.65}>
            <line
              x1={vertical ? at : start}
              x2={vertical ? at : end}
              y1={vertical ? start : at}
              y2={vertical ? end : at}
              stroke="currentColor"
              strokeWidth={1.25}
              strokeDasharray={snapped ? undefined : "4 4"}
            />
            {snapped &&
              [start, end].map((point) => (
                <circle
                  key={point}
                  cx={vertical ? at : point}
                  cy={vertical ? point : at}
                  r={2.5}
                  className="fill-background"
                  stroke="currentColor"
                  strokeWidth={1.5}
                />
              ))}
          </g>
        );
      })}
    </svg>
  );
}
