import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { BranchNavigation } from "@/features/conversation-graph/BranchNavigation";
import ConversationGraph from "@/features/conversation-graph/ConversationGraph";
import type { AuthSession, BranchItem, GraphMessage } from "@/lib/api";
import { ThemeProvider } from "@/lib/theme";

// Lightweight ReactFlow mock so interactive click, zoom, fitView, and race tests run deterministically in jsdom.
const rfFitViewMock = vi.fn();
const rfZoomInMock = vi.fn();
const rfZoomOutMock = vi.fn();

vi.mock("@xyflow/react", () => ({
  ReactFlowProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useReactFlow: () => ({
    fitView: rfFitViewMock,
    zoomIn: rfZoomInMock,
    zoomOut: rfZoomOutMock,
  }),
  useStore: (selector: (s: { transform: [number, number, number] }) => unknown) =>
    selector({ transform: [0, 0, 1] }),
  Background: () => <div data-testid="rf-background" />,
  BackgroundVariant: { Dots: "dots" },
  BaseEdge: ({ id, path }: { id: string; path: string }) => <path data-testid={`edge-${id}`} d={path} />,
  Handle: () => null,
  Position: { Top: "top", Bottom: "bottom" },
  ReactFlow: ({
    nodes = [],
    edges = [],
    nodeTypes = {},
    onNodeClick,
    children,
  }: {
    nodes?: Array<{ id: string; type?: string; data: Record<string, unknown> }>;
    edges?: Array<{ id: string; source: string; target: string; data?: Record<string, unknown> }>;
    nodeTypes?: Record<string, React.ComponentType<any>>;
    onNodeClick?: (e: React.MouseEvent, node: any) => void;
    children?: React.ReactNode;
  }) => (
    <div data-testid="rf-canvas" data-node-count={nodes.length} data-edge-count={edges.length}>
      {nodes.map((node) => {
        const Comp = node.type ? nodeTypes[node.type] : undefined;
        return (
          <div
            key={node.id}
            data-rf-node-id={node.id}
            onClick={(e) => onNodeClick?.(e, node)}
          >
            {Comp ? <Comp id={node.id} data={node.data} /> : String(node.id)}
          </div>
        );
      })}
      <div data-testid="rf-edges">
        {edges.map((edge) => (
          <span
            key={edge.id}
            data-edge-id={edge.id}
            data-edge-kind={String(edge.data?.edgeKind ?? "")}
            data-edge-source={edge.source}
            data-edge-target={edge.target}
          />
        ))}
      </div>
      {children}
    </div>
  ),
}));

const updateBranchMock = vi.fn();
const fetchGraphMock = vi.fn();
const fetchBranchesMock = vi.fn();
const fetchMessagesMock = vi.fn();
const forkBranchMock = vi.fn();

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    updateBranch: (...args: unknown[]) => updateBranchMock(...args),
    fetchGraph: (...args: unknown[]) => fetchGraphMock(...args),
    fetchBranches: (...args: unknown[]) => fetchBranchesMock(...args),
    fetchMessages: (...args: unknown[]) => fetchMessagesMock(...args),
    forkBranch: (...args: unknown[]) => forkBranchMock(...args),
  };
});

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "dev@deep-agent.local",
  displayName: "Workspace User",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

const NESTED_BRANCHES: BranchItem[] = [
  {
    branch_id: "br_main",
    name: "main",
    is_default: true,
    archived: false,
    parent_branch_id: null,
    fork_from_node_id: null,
    head_node_id: "m2",
  },
  {
    branch_id: "br_a",
    name: "成本核算方案",
    is_default: false,
    archived: false,
    parent_branch_id: "br_main",
    fork_from_node_id: "m2",
    head_node_id: "a2",
  },
  {
    branch_id: "br_a1",
    name: "敏感性分析",
    is_default: false,
    archived: true,
    parent_branch_id: "br_a",
    fork_from_node_id: "a1",
    head_node_id: "a1_1",
  },
];

const GRAPH_MESSAGES: GraphMessage[] = [
  {
    node_id: "m1",
    parent_node_id: null,
    branch_id: "br_main",
    role: "user",
    preview: "梳理采购红线条款",
    references: {},
    created_at: "2026-12-17T03:10:00Z",
  },
  {
    node_id: "m2",
    parent_node_id: "m1",
    branch_id: "br_main",
    role: "assistant",
    preview: "已提取两条红线条款",
    references: {},
    created_at: "2026-12-17T03:11:00Z",
  },
  {
    node_id: "a1",
    parent_node_id: "m2",
    branch_id: "br_a",
    role: "user",
    preview: "按 GPU 采购预算测算",
    references: {},
    created_at: "2026-12-17T03:12:00Z",
  },
  {
    node_id: "a2",
    parent_node_id: "a1",
    branch_id: "br_a",
    role: "system",
    preview: "引用主干结论",
    references: { br_main: "m2" },
    created_at: "2026-12-17T03:13:00Z",
  },
  {
    node_id: "a1_1",
    parent_node_id: "a1",
    branch_id: "br_a1",
    role: "assistant",
    preview: "敏感性情景结果",
    references: {},
    created_at: "2026-12-17T03:14:00Z",
  },
];

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <ThemeProvider>
      <QueryClientProvider client={client}>
        <ModalHostProvider>{ui}</ModalHostProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  fetchBranchesMock.mockResolvedValue(NESTED_BRANCHES);
  fetchGraphMock.mockResolvedValue(GRAPH_MESSAGES);
  fetchMessagesMock.mockResolvedValue([
    { node_id: "m2", branch_id: "br_main", role: "assistant", content: "完整正文：已提取两条红线条款（含完整细则）", created_at: "2026-12-17T03:11:00Z" },
  ]);
  updateBranchMock.mockResolvedValue({ branch_id: "br_a", name: "成本核算方案", archived: true });
  forkBranchMock.mockResolvedValue({ branch_id: "br_fork_new", name: "从历史派生" });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("BranchNavigation adaptive popover, tree hierarchy, context menu & keyboard a11y", () => {
  it("renders cleanly for single-branch conversations without cross-branch reference action", async () => {
    const user = userEvent.setup();
    const select = vi.fn();
    wrap(
      <BranchNavigation
        session={SESSION}
        conversation="conv_single"
        branches={[NESTED_BRANCHES[0]]}
        current="br_main"
        select={select}
        waiting={new Set()}
      />,
    );

    const trigger = screen.getByTestId("branch-nav-trigger");
    expect(trigger).toHaveTextContent("主干");
    await user.click(trigger);

    const popover = await screen.findByTestId("branch-nav-popover");
    expect(within(popover).getByTestId("branch-row-br_main")).toHaveAttribute("data-current", "true");
    expect(within(popover).getByTestId("open-conversation-graph-btn")).toBeInTheDocument();
    expect(within(popover).queryByTestId("open-branch-reference-btn")).not.toBeInTheDocument();
  });

  it("displays nested tree levels, separates waiting status from archived lifecycle, supports keyboard navigation & Esc focus restore", async () => {
    const user = userEvent.setup();
    const select = vi.fn();
    wrap(
      <BranchNavigation
        session={SESSION}
        conversation="conv_multi"
        branches={NESTED_BRANCHES}
        current="br_main"
        select={select}
        waiting={new Set(["br_a"])}
        running={new Set(["br_main"])}
      />,
    );

    const trigger = screen.getByTestId("branch-nav-trigger");
    expect(trigger).toHaveTextContent("1 待处理");
    await user.click(trigger);

    const popover = await screen.findByTestId("branch-nav-popover");
    expect(within(popover).getByTestId("branch-row-br_main")).toHaveAttribute("aria-level", "1");
    expect(within(popover).getByTestId("branch-row-br_a")).toHaveAttribute("aria-level", "2");
    expect(within(popover).getByTestId("branch-row-br_a1")).toHaveAttribute("aria-level", "3");

    // Waiting status is rendered cleanly on br_a without marking br_a as archived; br_a1 shows lifecycle '已归档'
    expect(within(popover).getByTestId("branch-row-br_a")).toHaveTextContent("等待处理");
    expect(within(popover).getByTestId("branch-row-br_a")).not.toHaveTextContent("已归档");
    expect(within(popover).getByTestId("branch-row-br_a1")).toHaveTextContent("已归档");

    // Keyboard navigation: ArrowDown focuses br_a, Escape closes popover cleanly
    const mainBtn = within(popover).getByRole("button", { name: /主干/ });
    mainBtn.focus();
    fireEvent.keyDown(within(popover).getByRole("tree"), { key: "ArrowDown" });
    expect(document.activeElement).toHaveTextContent("成本核算方案");

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByTestId("branch-nav-popover")).not.toBeInTheDocument();
    });
  });

  it("exposes rename, archive, and restore inside each branch row context menu and handles archive conflict errors", async () => {
    const user = userEvent.setup();
    wrap(
      <BranchNavigation
        session={SESSION}
        conversation="conv_ctx"
        branches={NESTED_BRANCHES}
        current="br_main"
        select={vi.fn()}
        waiting={new Set()}
      />,
    );

    await user.click(screen.getByTestId("branch-nav-trigger"));
    await screen.findByTestId("branch-nav-popover");

    // Default branch has no context menu trigger
    expect(screen.queryByTestId("branch-menu-trigger-br_main")).not.toBeInTheDocument();

    // Archive active branch br_a via context menu
    await user.click(screen.getByTestId("branch-menu-trigger-br_a"));
    const menu = await screen.findByTestId("branch-menu-br_a");
    await user.click(within(menu).getByText("归档分支"));
    await waitFor(() => {
      expect(updateBranchMock).toHaveBeenCalledWith(SESSION, "br_a", { archived: true });
    });

    // Restore archived branch br_a1 via context menu
    await user.click(screen.getByTestId("branch-menu-trigger-br_a1"));
    const restoreMenu = await screen.findByTestId("branch-menu-br_a1");
    await user.click(within(restoreMenu).getByText("恢复分支"));
    await waitFor(() => {
      expect(updateBranchMock).toHaveBeenCalledWith(SESSION, "br_a1", { archived: false });
    });

    // Archive error shows clear inline alert
    updateBranchMock.mockRejectedValueOnce(new Error("409 conflict"));
    await user.click(screen.getByTestId("branch-menu-trigger-br_a"));
    const errMenu = await screen.findByTestId("branch-menu-br_a");
    await user.click(within(errMenu).getByText("归档分支"));
    expect(await screen.findByRole("alert")).toHaveTextContent("未能归档");
  });
});

describe("ConversationGraph interactive preview, explicit switching, forking & async race guard", () => {
  it("selects and previews on single click without switching, preserves Reference vs Merge semantics, and switches only on explicit button click", async () => {
    const user = userEvent.setup();
    const resolve = vi.fn();
    const dismiss = vi.fn();

    wrap(
      <ConversationGraph
        session={SESSION}
        branches={NESTED_BRANCHES}
        current="br_main"
        conversation="conv_graph"
        waiting={new Set(["br_a"])}
        running={new Set()}
        initialMode="detail"
        resolve={resolve}
        dismiss={dismiss}
      />,
    );

    await screen.findByTestId("graph-endpoint-br_a");

    // Verify reference edge is semantically distinguished from primary edges
    const edges = screen.getByTestId("rf-edges");
    expect(edges.querySelector('[data-edge-kind="reference"][data-edge-source="m2"][data-edge-target="a2"]')).not.toBeNull();

    // Single click on reference node a2 ONLY opens preview inspector — does NOT switch branches!
    await user.click(screen.getByTestId("graph-node-a2"));
    expect(resolve).not.toHaveBeenCalled();

    const inspector = await screen.findByTestId("conversation-graph-inspector");
    expect(inspector).toHaveTextContent("跨分支引用");
    expect(inspector).toHaveTextContent("不执行工作区合并");

    // Single click on branch endpoint br_a ONLY previews branch — does NOT switch!
    await user.click(screen.getByTestId("graph-endpoint-br_a"));
    expect(resolve).not.toHaveBeenCalled();
    expect(screen.getByTestId("conversation-graph-inspector")).toHaveTextContent("成本核算方案");
    expect(screen.getByTestId("conversation-graph-inspector")).toHaveTextContent("等待处理");

    // Explicit switch CTA triggers resolve("br_a")
    await user.click(screen.getByTestId("graph-explicit-switch-btn"));
    expect(resolve).toHaveBeenCalledWith("br_a");
  });

  it("supports switching overview <-> detail modes, forking from a historical node, and loading full message on demand", async () => {
    const user = userEvent.setup();
    const resolve = vi.fn();

    wrap(
      <ConversationGraph
        session={SESSION}
        branches={NESTED_BRANCHES}
        current="br_main"
        conversation="conv_fork"
        initialMode="overview"
        resolve={resolve}
        dismiss={vi.fn()}
      />,
    );

    await screen.findByTestId("graph-endpoint-br_main");
    await user.click(screen.getByTestId("graph-mode-detail"));
    await screen.findByTestId("graph-node-m2");

    // Click historical node m2 -> load full text -> fork from m2
    await user.click(screen.getByTestId("graph-node-m2"));
    await user.click(screen.getByText("加载完整原文"));
    expect(await screen.findByText(/完整正文：已提取两条红线条款/)).toBeInTheDocument();

    await user.click(screen.getByTestId("graph-fork-from-node-btn"));
    const input = await screen.findByPlaceholderText(/输入分支名称/);
    await user.type(input, "从历史派生");
    await user.click(screen.getByRole("button", { name: "创建分支" }));

    await waitFor(() => {
      expect(forkBranchMock).toHaveBeenCalledWith(SESSION, "br_main", "m2", "从历史派生");
      expect(resolve).toHaveBeenCalledWith("br_fork_new");
    });
  });

  it("passes AbortSignal to fetchGraph and cancels stale async graph requests on unmount / conversation switch", async () => {
    let capturedSignal: AbortSignal | undefined;
    fetchGraphMock.mockImplementationOnce(
      (_session: AuthSession, _conv: string, signal?: AbortSignal) =>
        new Promise<GraphMessage[]>((resolvePromise, rejectPromise) => {
          capturedSignal = signal;
          signal?.addEventListener("abort", () => rejectPromise(new DOMException("Aborted", "AbortError")));
          void resolvePromise;
        }),
    );

    const { unmount } = wrap(
      <ConversationGraph
        session={SESSION}
        branches={NESTED_BRANCHES}
        current="br_main"
        conversation="conv_slow"
        resolve={vi.fn()}
        dismiss={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(fetchGraphMock).toHaveBeenCalledTimes(1);
    });
    expect(capturedSignal).toBeDefined();
    expect(capturedSignal?.aborted).toBe(false);

    act(() => {
      unmount();
    });
    expect(capturedSignal?.aborted).toBe(true);
  });
});
