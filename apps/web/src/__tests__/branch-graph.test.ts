import { describe, expect, it } from "vitest";

import { layoutGraph } from "@/features/conversation-graph/ConversationGraph";
import {
  analyzeConversationDag,
  buildBranchTree,
  endpointNodeId,
  stripPreviewMarkdown,
} from "@/features/conversation-graph/graphModel";
import type { BranchItem, GraphMessage } from "@/lib/api";

describe("Conversation DAG analysis and dual-mode evolution graph layout", () => {
  it("keeps shared ancestry unique and routes reference edges through ELK", async () => {
    const messages: GraphMessage[] = [
      { node_id: "a", parent_node_id: null, role: "user", preview: "A", branch_id: "main", references: {} },
      { node_id: "b", parent_node_id: "a", role: "assistant", preview: "B", branch_id: "side", references: {} },
      { node_id: "c", parent_node_id: "a", role: "system", preview: "C", branch_id: "main", references: { side: "b" } },
    ];
    const branches: BranchItem[] = ["main", "side"].map((id, i) => ({
      branch_id: id,
      name: id,
      is_default: !i,
      archived: false,
      parent_branch_id: i ? "main" : null,
      fork_from_node_id: i ? "a" : null,
      head_node_id: i ? "b" : "c",
    }));

    const { nodes, edges } = await layoutGraph(messages, branches, "main");
    expect(nodes).toHaveLength(5);
    expect(new Set(nodes.map((n) => JSON.stringify(n.position))).size).toBe(5);
    expect(edges.filter((e) => e.style?.strokeDasharray).map((e) => e.source)).toEqual(["b"]);
    expect(edges.every((e) => String(e.data?.path).startsWith("M"))).toBe(true);
  });

  it("treats BranchItem.head_node_id as the authoritative terminal node even when message order differs or branch is newly forked empty", async () => {
    const messages: GraphMessage[] = [
      { node_id: "n1", parent_node_id: null, role: "user", preview: "第一轮", branch_id: "main", references: {} },
      { node_id: "n2", parent_node_id: "n1", role: "assistant", preview: "第二轮", branch_id: "main", references: {} },
      // Extra message belonging to main appended later in array, while main.head_node_id stays n2:
      { node_id: "n3_orphan", parent_node_id: "n2", role: "user", preview: "未指向的尾节点", branch_id: "main", references: {} },
    ];
    const branches: BranchItem[] = [
      {
        branch_id: "main",
        name: "main",
        is_default: true,
        archived: false,
        parent_branch_id: null,
        fork_from_node_id: null,
        head_node_id: "n2",
      },
      {
        branch_id: "empty_fork",
        name: "空派生分支",
        is_default: false,
        archived: false,
        parent_branch_id: "main",
        fork_from_node_id: "n1",
        head_node_id: null,
      },
    ];

    const dag = analyzeConversationDag(messages, branches, "main");
    expect(dag.branchHeadNodeId.get("main")).toBe("n2");
    expect(dag.branchHeadNodeId.get("empty_fork")).toBe("n1");
    expect(dag.activeNodeIds.has("n2")).toBe(true);
    expect(dag.activeNodeIds.has("n3_orphan")).toBe(false);
    expect(dag.forkPoints.has("n1")).toBe(true);

    const { edges } = await layoutGraph(messages, branches, "main", { mode: "detail" });
    const mainStem = edges.find((e) => e.target === endpointNodeId("main"));
    const forkStem = edges.find((e) => e.target === endpointNodeId("empty_fork"));
    expect(mainStem?.source).toBe("n2");
    expect(forkStem?.source).toBe("n1");
  });

  it("supports single-branch and multi-level nested branch hierarchies with active-path highlighting", async () => {
    const branches: BranchItem[] = [
      { branch_id: "main", name: "main", is_default: true, archived: false, parent_branch_id: null, fork_from_node_id: null, head_node_id: "m2" },
      { branch_id: "br_a", name: "方案 A", is_default: false, archived: false, parent_branch_id: "main", fork_from_node_id: "m2", head_node_id: "a2" },
      { branch_id: "br_a1", name: "方案 A · 细化", is_default: false, archived: false, parent_branch_id: "br_a", fork_from_node_id: "a1", head_node_id: "a1_1" },
      { branch_id: "br_b", name: "方案 B", is_default: false, archived: true, parent_branch_id: "main", fork_from_node_id: "m2", head_node_id: "b1" },
    ];
    const tree = buildBranchTree(branches);
    expect(tree.map((t) => [t.branch.branch_id, t.depth])).toEqual([
      ["main", 0],
      ["br_a", 1],
      ["br_a1", 2],
      ["br_b", 1],
    ]);

    const messages: GraphMessage[] = [
      { node_id: "m1", parent_node_id: null, role: "user", preview: "**需求** 概述", branch_id: "main", references: {}, created_at: "2026-12-17T03:00:00Z" },
      { node_id: "m2", parent_node_id: "m1", role: "assistant", preview: "初始回复", branch_id: "main", references: {}, created_at: "2026-12-17T03:01:00Z" },
      { node_id: "a1", parent_node_id: "m2", role: "user", preview: "探索方案 A", branch_id: "br_a", references: {}, created_at: "2026-12-17T03:02:00Z" },
      { node_id: "a2", parent_node_id: "a1", role: "assistant", preview: "方案 A 结论", branch_id: "br_a", references: {}, created_at: "2026-12-17T03:03:00Z" },
      { node_id: "a1_1", parent_node_id: "a1", role: "assistant", preview: "方案 A 细化结论", branch_id: "br_a1", references: {}, created_at: "2026-12-17T03:04:00Z" },
      { node_id: "b1", parent_node_id: "m2", role: "user", preview: "探索方案 B", branch_id: "br_b", references: {}, created_at: "2026-12-17T03:05:00Z" },
    ];

    const res = await layoutGraph(messages, branches, "br_a1", { mode: "detail" });
    // Shared ancestors m1, m2, a1 appear exactly once and are marked active for br_a1; a2 and b1 are dimmed.
    expect(res.nodes.filter((n) => n.id === "m1")).toHaveLength(1);
    const byId = new Map(res.nodes.map((n) => [n.id, n.data]));
    expect(byId.get("m1")?.kind === "message" && byId.get("m1")?.isActivePath).toBe(true);
    expect(byId.get("m1")?.kind === "message" && byId.get("m1")?.preview).toBe("需求 概述");
    expect(byId.get("m2")?.kind === "message" && byId.get("m2")?.isForkPoint).toBe(true);
    expect(byId.get("a1")?.kind === "message" && byId.get("a1")?.isForkPoint).toBe(true);
    expect(byId.get("a2")?.kind === "message" && byId.get("a2")?.isActivePath).toBe(false);
    expect(byId.get("b1")?.kind === "message" && byId.get("b1")?.isActivePath).toBe(false);
    expect(byId.get(endpointNodeId("br_a1"))?.kind === "endpoint" && byId.get(endpointNodeId("br_a1"))?.isCurrent).toBe(true);
    expect(byId.get(endpointNodeId("br_b"))?.kind === "endpoint" && byId.get(endpointNodeId("br_b"))?.archived).toBe(true);

    // Single-branch conversation also lays out cleanly.
    const single = await layoutGraph(messages.slice(0, 2), [branches[0]], "main", { mode: "detail" });
    expect(single.nodes).toHaveLength(3);
  });

  it("folds long linear segments as view-only projections without mutating real DAG and auto-expands search hits", async () => {
    const messages: GraphMessage[] = [];
    for (let i = 1; i <= 40; i += 1) {
      messages.push({
        node_id: `m${i}`,
        parent_node_id: i === 1 ? null : `m${i - 1}`,
        role: i % 2 === 1 ? "user" : "assistant",
        preview: i === 20 ? "关键审批阈值 50 万元" : `第 ${i} 条对话记录`,
        branch_id: "main",
        references: {},
        created_at: `2026-12-17T03:${String(i % 60).padStart(2, "0")}:00Z`,
      });
    }
    // Fork a secondary branch at m25 with 15 messages
    for (let j = 1; j <= 15; j += 1) {
      messages.push({
        node_id: `s${j}`,
        parent_node_id: j === 1 ? "m25" : `s${j - 1}`,
        role: j % 2 === 1 ? "user" : "assistant",
        preview: `派生路径消息 ${j}`,
        branch_id: "side",
        references: {},
      });
    }
    const branches: BranchItem[] = [
      { branch_id: "main", name: "main", is_default: true, archived: false, parent_branch_id: null, fork_from_node_id: null, head_node_id: "m40" },
      { branch_id: "side", name: "派生方案", is_default: false, archived: false, parent_branch_id: "main", fork_from_node_id: "m25", head_node_id: "s15" },
    ];

    // Detail mode automatically collapses long linear interior runs
    const detail = await layoutGraph(messages, branches, "main", { mode: "detail" });
    expect(detail.dag.messages).toHaveLength(55); // Real DAG remains intact
    expect(detail.totalCollapsedSegments).toBeGreaterThanOrEqual(2);
    expect(detail.nodes.length).toBeLessThan(25);

    // Overview mode compresses even further into a clean evolution skeleton
    const overview = await layoutGraph(messages, branches, "main", { mode: "overview" });
    expect(overview.nodes.length).toBeLessThan(detail.nodes.length);
    expect(overview.nodes.some((n) => n.id === "m25")).toBe(true); // Fork landmark preserved
    expect(overview.nodes.some((n) => n.id === endpointNodeId("main"))).toBe(true);
    expect(overview.nodes.some((n) => n.id === endpointNodeId("side"))).toBe(true);

    // Expanding a single segment unfolds those nodes on demand
    const firstSegId = Array.from(detail.segments.keys())[0];
    const expanded = await layoutGraph(messages, branches, "main", {
      mode: "detail",
      expandedSegmentIds: new Set([firstSegId]),
    });
    expect(expanded.nodes.length).toBeGreaterThan(detail.nodes.length);

    // Searching inside a collapsed segment auto-expands it so m20 becomes directly visible
    const searched = await layoutGraph(messages, branches, "main", {
      mode: "detail",
      searchQuery: "50 万元",
    });
    expect(searched.matchingNodeIds).toContain("m20");
    expect(searched.nodes.some((n) => n.id === "m20")).toBe(true);
  });

  it("strips raw markdown formatting from preview snippets cleanly", () => {
    expect(stripPreviewMarkdown("### **重要条款**：查看 [内控红线](https://x.test) 与 `TRV-01`")).toBe(
      "重要条款：查看 内控红线 与 TRV-01",
    );
  });
});
