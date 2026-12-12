"use client";

import { useQuery } from "@tanstack/react-query";
import { Background, BaseEdge, Controls, ReactFlow, type Edge, type EdgeProps, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import ELK, { type ElkNode } from "elkjs/lib/elk.bundled.js";
import { Loader2 } from "lucide-react";
import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { fetchGraph, type AuthSession, type BranchItem, type GraphMessage } from "@/lib/api";
import { useTheme } from "@/lib/theme";

const edgeTypes = {
  lineage: ({ id, data, style }: EdgeProps) => <BaseEdge id={id} path={String(data?.path)} style={style} />,
};

export async function layoutGraph(messages: GraphMessage[], branches: BranchItem[], current: string) {
  const edges: Edge[] = [];
  function connect(source: string, target: string, reference = false) {
    edges.push({
      id: source + "/" + target + (reference ? "/ref" : ""),
      source, target,
      style: reference ? { stroke: "#818cf8", strokeDasharray: "5 4", strokeWidth: 2 } : { strokeWidth: 1.5 },
    });
  }
  const items = messages.map(m => {
    if (m.parent_node_id) connect(m.parent_node_id, m.node_id);
    for (const source of new Set(Object.values(m.references))) connect(source, m.node_id, true);
    return { id: m.node_id, branch: m.branch_id, title: m.role === "assistant" ? "Agent" : m.role === "user" ? "你" : "引用",
      text: m.preview, head: false };
  });
  const heads = new Map(branches.map(b => [b.branch_id, b.fork_from_node_id]));
  for (const m of messages) heads.set(m.branch_id, m.node_id);
  for (const branch of branches) {
    const parent = heads.get(branch.branch_id);
    if (parent) connect(parent, branch.branch_id);
    items.push({ id: branch.branch_id, branch: branch.branch_id,
      title: branch.archived ? "已归档" : branch.branch_id === current ? "当前分支" : "分支",
      text: branch.is_default ? "主干" : branch.name, head: true });
  }
  const graph: ElkNode = await new ELK().layout({
    id: "root",
    layoutOptions: { "elk.algorithm": "layered", "elk.direction": "DOWN", "elk.layered.spacing.nodeNodeBetweenLayers": "42" },
    children: items.map(({ id }) => ({ id, width: 202, height: 74 })),
    edges: edges.map(edge => ({ id: edge.id, sources: [edge.source], targets: [edge.target] })),
  });
  // Keep ELK's routing around intermediate nodes, including edges that span multiple levels.
  const routes = new Map(graph.edges?.map(edge => [edge.id, edge.sections?.[0]]));
  for (const edge of edges) {
    const route = routes.get(edge.id);
    if (!route) continue;
    const points = [route.startPoint, ...(route.bendPoints ?? []), route.endPoint];
    edge.type = "lineage";
    edge.data = { path: "M" + points.map(p => p.x + "," + p.y).join(" L") };
  }
  const positions = new Map(graph.children?.map(node => [node.id, { x: node.x!, y: node.y! }]));
  const nodes: Node[] = items.map(item => ({
    id: item.id, type: item.head ? "output" : "default",
    position: positions.get(item.id)!, ariaLabel: item.title + " " + item.text,
    style: { width: 202, height: 74, borderRadius: 12, textAlign: "left",
      border: item.head && item.branch === current ? "2px solid #818cf8" : undefined },
    data: { branch: item.branch, label: (
      <div className="flex h-full flex-col justify-center gap-1">
        <div className="text-[11px] text-muted-foreground">{item.title}</div>
        <div className="line-clamp-2 text-sm leading-4 [overflow-wrap:anywhere]">{item.text}</div>
      </div>
    ) },
  }));
  return { nodes, edges };
}

export default function ConversationGraph({ session, branches, current, conversation, resolve }: ModalComponentProps<string> & {
  session: AuthSession; branches: BranchItem[]; current: string; conversation: string;
}) {
  const { theme } = useTheme();
  const { data, isError } = useQuery({
    queryKey: ["graph", session.tenantId, conversation, current],
    queryFn: async () => layoutGraph(await fetchGraph(session, conversation), branches, current),
    gcTime: 0, retry: false, refetchOnWindowFocus: false,
  });
  return (
    <div className="min-w-0 space-y-3">
      <h2 className="font-medium">对话图谱</h2>
      <div className="grid h-[72dvh] min-w-0 place-items-center overflow-hidden rounded-xl border">
        {data ? (
          <ReactFlow {...data} edgeTypes={edgeTypes} colorMode={theme} fitView fitViewOptions={{ padding: 0.15, maxZoom: 1.1 }}
            nodesDraggable={false} nodesConnectable={false} onNodeClick={(_, node) => resolve(String(node.data.branch))}>
            <Background />
            <Controls showInteractive={false} />
          </ReactFlow>
        ) : isError ? "无法加载图谱" : <Loader2 className="size-4 animate-spin" />}
      </div>
    </div>
  );
}
