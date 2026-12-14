import { describe, expect, it } from "vitest";
import { alignDrag } from "@/features/workflows/WorkflowAlignment";

const nodes = [
  { id: "moving", position: { x: 0, y: 0 }, data: {} },
  { id: "above", position: { x: 100, y: -150 }, data: {} },
  { id: "left", position: { x: -300, y: 200 }, data: {} },
];
const drag = (x: number, y: number, zoom = 1) =>
  alignDrag(nodes, [{ id: "moving", type: "position", position: { x, y } }], zoom);

describe("workflow alignment", () => {
  it("snaps both axes independently without matching the dragged node itself", () => {
    expect(drag(104, 195).positions.get("moving")).toEqual({ x: 100, y: 200 });
    expect(drag(104, 195).guides).toHaveLength(2);
    expect(drag(1, 1).guides).toEqual([]);
  });
  it("uses screen pixels for previews and snapping", () => {
    expect(drag(110, 300, 0.5).positions.get("moving")?.x).toBe(100);
    expect(drag(110, 300).guides[0].snapped).toBe(false);
    expect(drag(110, 300).positions.get("moving")?.x).toBe(110);
    expect(drag(110, 300, 2).guides).toEqual([]);
  });
  it("keeps the preview on the same centre line with fractional coordinates", () => {
    for (const x of [108.0952380952381, 104.3, 100]) {
      expect(drag(x, 300, 1.05).guides[0].coordinate).toBe(214);
    }
  });
  it("matches measured edges and preserves multi-selection offsets", () => {
    const aligned = alignDrag(
      [
        ...nodes.slice(0, 2),
        { id: "other", position: { x: 151, y: 0 }, data: {} },
        { id: "right", position: { x: 110, y: 400 }, measured: { width: 268 }, data: {} },
      ],
      [
        { id: "moving", type: "position", position: { x: 148, y: 80 } },
        { id: "other", type: "position", position: { x: 400, y: 80 } },
      ],
      1,
    );
    expect(aligned.positions.get("moving")?.x).toBe(150);
    expect(aligned.positions.get("other")?.x).toBe(402);
  });
});
