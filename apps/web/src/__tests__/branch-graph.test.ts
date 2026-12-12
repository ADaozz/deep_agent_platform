import { expect, it } from "vitest";
import { layoutGraph } from "@/features/conversation-graph/ConversationGraph";
import type { BranchItem, GraphMessage } from "@/lib/api";

it("keeps shared ancestry unique and routes reference edges through ELK", async () => {
  const messages: GraphMessage[] = [
    { node_id: "a", parent_node_id: null, role: "user", preview: "A", branch_id: "main", references: {} },
    { node_id: "b", parent_node_id: "a", role: "assistant", preview: "B", branch_id: "side", references: {} },
    { node_id: "c", parent_node_id: "a", role: "system", preview: "C", branch_id: "main", references: { side: "b" } },
  ];
  const branches: BranchItem[] = ["main", "side"].map((id, i) => ({
    branch_id: id, name: id, is_default: !i, archived: false, parent_branch_id: i ? "main" : null,
    fork_from_node_id: i ? "a" : null, head_node_id: i ? "b" : "c",
  }));
  const { nodes, edges } = await layoutGraph(messages, branches, "main");
  expect(nodes).toHaveLength(5);
  expect(new Set(nodes.map(n => JSON.stringify(n.position))).size).toBe(5);
  expect(edges.filter(e => e.style?.strokeDasharray).map(e => e.source)).toEqual(["b"]);
  expect(edges.every(e => String(e.data?.path).startsWith("M"))).toBe(true);
});
