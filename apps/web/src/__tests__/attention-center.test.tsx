import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { anchorToCoords, TRIGGER_SIZE } from "@/features/attention/useDraggableAnchor";
import { AttentionCenter } from "@/features/attention/AttentionCenter";
import { useAttentionStore } from "@/features/attention/attentionStore";
import { buildAttentionTree } from "@/features/attention/attentionTree";
import { computeFloatingPosition } from "@/features/attention/useFloatingPosition";
import type { ActivityOverview, AttentionItem, AuthSession } from "@/lib/api";
import { parseWorkspaceRoute, workspaceRouteToUrl } from "@/lib/navigation";

const SESSION: AuthSession = {
  token: "tok_alice",
  principalId: "usr_alice",
  email: "alice@example.com",
  displayName: "Alice",
  tenantId: "ten_org",
  workspaceId: "ws_org",
};

const SAMPLE_ITEMS: AttentionItem[] = [
  {
    id: "att_1",
    item_id: "run:r_1",
    dedup_key: "run:r_1:wait:int_1",
    kind: "human_input",
    type: "human_choice",
    title: "数据分析方案",
    description: "等待确认分析范围",
    summary: "等待确认分析范围",
    severity: "high",
    status: "open",
    version: 1,
    tenant_id: "ten_org",
    org_id: "ten_org",
    org_name: "研发组织",
    is_personal: false,
    project_id: "proj_1",
    project_name: "平台开发项目",
    group_id: "grp_1",
    group_name: "研发协同群",
    agent_id: "gag_res",
    agent_name: "研究员",
    session_id: "conv_m1",
    branch_id: "br_m1",
    run_id: "r_1",
    dismissible: false,
    created_at: new Date(Date.now() - 120_000).toISOString(),
    updated_at: new Date(Date.now() - 120_000).toISOString(),
  },
  {
    id: "att_1_dup",
    item_id: "run:r_1",
    dedup_key: "run:r_1:wait:int_1",
    kind: "human_input",
    type: "human_choice",
    title: "数据分析方案",
    description: "重复事件",
    summary: "重复事件",
    severity: "high",
    status: "open",
    version: 1,
    tenant_id: "ten_org",
    org_id: "ten_org",
    org_name: "研发组织",
    is_personal: false,
    project_id: "proj_1",
    project_name: "平台开发项目",
    group_id: "grp_1",
    group_name: "研发协同群",
    agent_id: "gag_res",
    agent_name: "研究员",
    session_id: "conv_m1",
    branch_id: "br_m1",
    run_id: "r_1",
    dismissible: false,
    created_at: new Date(Date.now() - 120_000).toISOString(),
    updated_at: new Date(Date.now() - 120_000).toISOString(),
  },
  {
    id: "att_2",
    item_id: "wfr:wfr_9",
    dedup_key: "wfr:wfr_9:node:rev_1:1",
    kind: "approval",
    type: "human_approval",
    title: "验收标准审查",
    description: "节点「总监确认」等待人工确认",
    summary: "流程等待确认：验收标准审查",
    severity: "critical",
    status: "open",
    version: 1,
    tenant_id: "ten_org",
    org_id: "ten_org",
    org_name: "研发组织",
    is_personal: false,
    workflow_id: "wf_9",
    workflow_name: "验收标准审查",
    workflow_run_id: "wfr_9",
    node_id: "rev_1",
    dismissible: false,
    created_at: new Date(Date.now() - 600_000).toISOString(),
    updated_at: new Date(Date.now() - 600_000).toISOString(),
  },
];

const SAMPLE_ACTIVITY: ActivityOverview = {
  window_hours: 24,
  active_group_count: 1,
  session_run_count: 4,
  workflow_run_count: 2,
  new_deliverable_count: 1,
  generated_at: new Date().toISOString(),
  groups: [
    {
      group_id: "grp_1",
      group_name: "研发协同群",
      org_id: "ten_org",
      org_name: "研发组织",
      project_id: "proj_1",
      project_name: "平台开发项目",
      session_run_count: 4,
      workflow_run_count: 2,
      active_agent_count: 2,
      new_file_count: 1,
      recent_deliverables: [
        {
          artifact_id: "art_1",
          filename: "summary_report.docx",
          content_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          created_at: new Date().toISOString(),
        },
      ],
      latest_sender_name: "研究员",
      latest_message_excerpt: "已提交工作流接口方案。",
      last_activity_at: new Date().toISOString(),
    },
  ],
  recent_items: [],
};

describe("Global Attention Center", () => {
  beforeEach(() => {
    useAttentionStore.setState({
      isOpen: false,
      activeTab: "activity",
      anchor: { edge: "right", yRatio: 0.88 },
      collapsedNodeIds: {},
      identityKey: null,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("merges common parents, compresses single-child paths, deduplicates counts, and sorts by severity", () => {
    const tree = buildAttentionTree(SAMPLE_ITEMS);
    expect(tree).toHaveLength(1);
    const orgRoot = tree[0];
    expect(orgRoot.label).toBe("研发组织");
    // 3 input items with 1 duplicate dedup_key -> unique count == 2
    expect(orgRoot.count).toBe(2);
    expect(orgRoot.maxSeverity).toBe("critical");

    // Two children under 研发组织: workflow node (critical) sorted before compressed project/group/agent path (high)
    expect(orgRoot.children).toHaveLength(2);
    expect(orgRoot.children[0].maxSeverity).toBe("critical");
    expect(orgRoot.children[0].label).toBe("验收标准审查");
    expect(orgRoot.children[1].label).toBe("平台开发项目 / 研发协同群 / 研究员");
  });

  it("keeps the entire bell above the split composer when the viewport shrinks", () => {
    const anchor = { edge: "right" as const, yRatio: 0.88 };
    const { y } = anchorToCoords(anchor, 1366, 768, 144);
    expect(y + TRIGGER_SIZE).toBeLessThanOrEqual(768 - 144);
    expect(anchorToCoords(anchor, 1366, 768).y).toBeGreaterThan(y);
  });

  it("computes viewport-clamped floating positions and falls back to bottom-sheet on narrow viewports", () => {
    const desktopRight = computeFloatingPosition({
      triggerX: 1216,
      triggerY: 700,
      viewportWidth: 1280,
      viewportHeight: 800,
    });
    expect(desktopRight.mode).toBe("popover");
    expect((desktopRight.left ?? 0) + desktopRight.width).toBeLessThanOrEqual(1280 - 16);
    expect(desktopRight.top ?? 0).toBeGreaterThanOrEqual(16);

    const desktopTopLeft = computeFloatingPosition({
      triggerX: 16,
      triggerY: 16,
      viewportWidth: 1280,
      viewportHeight: 800,
    });
    expect(desktopTopLeft.mode).toBe("popover");
    expect(desktopTopLeft.left).toBe(16);
    expect(desktopTopLeft.top).toBe(16 + 48 + 12);

    const mobile = computeFloatingPosition({
      triggerX: 300,
      triggerY: 700,
      viewportWidth: 420,
      viewportHeight: 844,
    });
    expect(mobile.mode).toBe("bottom-sheet");
  });

  it("lazy-loads activity only when open on Activity tab, chooses smart default tab, rings ONLY on new block with 3s cooldown, and deep-links workflow node", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockImplementation((q: string) => ({
        matches: false,
        media: q,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    );
    let itemsPayload: AttentionItem[] = [];
    let activityCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/attention/events")) {
        // Keep SSE silent cleanly without spamming errors
        return new Response("", { status: 200, headers: { "Content-Type": "text/event-stream" } });
      }
      if (url.endsWith("/attention")) {
        return new Response(JSON.stringify(itemsPayload), { status: 200 });
      }
      if (url.includes("/attention/activity")) {
        activityCalls += 1;
        return new Response(JSON.stringify(SAMPLE_ACTIVITY), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const onSelectAttention = vi.fn();
    const onOpenGroup = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <AttentionCenter
          session={SESSION}
          onSelectAttention={onSelectAttention}
          onOpenGroup={onOpenGroup}
          onSelectStandalone={vi.fn()}
        />
      </QueryClientProvider>,
    );

    const trigger = screen.getByTestId("attention-floating-trigger");
    // 0 blocking items -> no badge & no ring motion on initial load; activity endpoint NOT fetched yet!
    expect(screen.queryByTestId("attention-floating-badge")).not.toBeInTheDocument();
    expect(activityCalls).toBe(0);

    // Clicking trigger with 0 blocking items defaults to 动态概览 and lazy-fetches /attention/activity
    fireEvent.click(trigger);
    await waitFor(() => {
      expect(screen.getByTestId("attention-activity-panel")).toBeInTheDocument();
    });
    expect(activityCalls).toBe(1);
    expect(screen.getByText("研发协同群")).toBeInTheDocument();
    expect(screen.getByText("summary_report.docx")).toBeInTheDocument();

    // While open on 动态概览, new blocking item arrives: badge updates without hijacking active tab!
    itemsPayload = [SAMPLE_ITEMS[2]];
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ["attention", SESSION.tenantId, SESSION.principalId] });
    });
    await waitFor(() => {
      const badge = screen.getByTestId("attention-floating-badge");
      expect(badge).toHaveTextContent("1");
      expect(badge.className).toContain("bg-red-500");
    });
    expect(screen.getByTestId("attention-tab-activity")).toHaveAttribute("aria-selected", "true");
    // New block triggered shake class cleanly (note: JSDOM matches default matchMedia undefined -> prefersReducedMotion false)
    const shakeEl = screen.getByTestId("attention-floating-trigger-anchor").firstElementChild;
    expect(shakeEl?.className).toMatch(/dap-attention-shake-(a|b)/);

    // Switch to 待处理 tab and jump to workflow node
    fireEvent.click(screen.getByTestId("attention-tab-pending"));
    expect(screen.getByTestId("attention-tree-list")).toBeInTheDocument();
    fireEvent.click(screen.getByText("验收标准审查"));
    expect(onSelectAttention).toHaveBeenCalledWith(SAMPLE_ITEMS[2]);
    // Jumping closes panel so user focuses destination cleanly, without clearing badge (read != resolved!)
    expect(screen.queryByTestId("attention-floating-panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("attention-floating-badge")).toHaveTextContent("1");

    // Reopening with >0 blocking items defaults to 待处理 tab
    fireEvent.click(trigger);
    expect(screen.getByTestId("attention-tab-pending")).toHaveAttribute("aria-selected", "true");

    // Clearing all blocking items keeps panel open (never yanks panel away while inspecting)
    itemsPayload = [];
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ["attention", SESSION.tenantId, SESSION.principalId] });
    });
    await waitFor(() => {
      expect(screen.getByTestId("attention-empty-state")).toBeInTheDocument();
    });
    expect(screen.getByTestId("attention-floating-panel")).toBeInTheDocument();

    // Switching user identity resets open panel cleanly
    rerender(
      <QueryClientProvider client={qc}>
        <AttentionCenter
          session={{ ...SESSION, principalId: "usr_bob" }}
          onSelectAttention={onSelectAttention}
          onOpenGroup={onOpenGroup}
          onSelectStandalone={vi.fn()}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId("attention-floating-panel")).not.toBeInTheDocument();
    });
  });

  it("serializes and parses workflow nodeId deep links cleanly", () => {
    const url = workspaceRouteToUrl({
      kind: "workflow",
      workflowId: "wf_1",
      runId: "wfr_2",
      nodeId: "rev_3",
    });
    expect(url).toBe("/workflows/wf_1?run=wfr_2&node=rev_3");
    expect(parseWorkspaceRoute("/workflows/wf_1", "run=wfr_2&node=rev_3")).toEqual({
      kind: "workflow",
      workflowId: "wf_1",
      runId: "wfr_2",
      nodeId: "rev_3",
    });
  });
});
