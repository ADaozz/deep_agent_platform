const resourceKinds = {
  manual_action: "manual_action",
  execution_session: "conversation",
  workflow: "workflow",
  workflow_run: "workflow_run",
  file: "file",
  artifact: "artifact",
  knowledge_space: "knowledge_space",
  project: "project",
  group: "group",
  conversation: "conversation",
  attention: "attention",
  approval: "approval",
} as const;

const manualDestinations = new Set([
  "attention", "connectors", "conversations", "credentials", "files", "groups", "knowledge",
  "management", "memory", "models", "profile", "projects", "skills", "workflows",
]);
const coordinates = ["destination", "group_id", "branch_id", "message_id", "version_id", "node_id", "workflow_id", "project_id", "workspace_id"] as const;
type ResourceKind = keyof typeof resourceKinds;
type GroupResource = {
  type: (typeof resourceKinds)[ResourceKind];
  id: string;
} & Partial<Record<(typeof coordinates)[number], string>>;

interface BlockBase {
  block_id: string;
  title: string;
}

export interface ResourceBlock extends BlockBase {
  type: ResourceKind;
  resource: GroupResource;
  status?: string;
  reason?: string;
  agent_name?: string;
  task_id?: string;
  progress?: number;
  duration_ms?: number;
  size_bytes?: number;
  content_type?: string;
  version?: string;
  node_name?: string;
  phase?: string;
}

type ErrorBlock = BlockBase & { type: "error" };
type TaskGroup = BlockBase & { type: "task_group"; items: (ResourceBlock | ErrorBlock)[] };
export type GroupMessageBlock = ResourceBlock | ErrorBlock | TaskGroup;

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const id = (v: unknown): v is string => typeof v === "string" && /^[\w-][\w.:-]{0,255}$/.test(v);
const label = (v: unknown) => typeof v === "string" && v.trim() ? v.trim().slice(0, 256) : undefined;
const amount = (v: unknown, max = Number.MAX_SAFE_INTEGER) =>
  typeof v === "number" && v >= 0 && v <= max ? v : undefined;

function unavailable(block_id: string): ErrorBlock {
  return { type: "error", block_id, title: "资源不可用" };
}

function parseResource(raw: unknown, fallback: string): ResourceBlock | ErrorBlock {
  if (!record(raw) || !id(raw.block_id)) return unavailable(fallback);
  const { block_id, type, resource } = raw;
  const title = label(raw.title);
  if (type === "error") return { type, block_id, title: title ?? "资源不可用" };
  if (!title || typeof type !== "string" || !Object.hasOwn(resourceKinds, type) || !record(resource)
    || !id(resource.id) || "url" in raw || "href" in raw || "url" in resource || "href" in resource) {
    return unavailable(block_id);
  }
  const kind = type as ResourceKind;
  if (resource.type !== resourceKinds[kind] || (kind === "workflow_run" && !id(resource.workflow_id))) {
    return unavailable(block_id);
  }
  if (kind === "manual_action" && (!id(resource.group_id) || !id(resource.destination)
    || !manualDestinations.has(resource.destination) || !label(raw.reason))) return unavailable(block_id);
  const target: GroupResource = { type: resourceKinds[kind], id: resource.id };
  for (const key of coordinates) {
    const value = resource[key];
    if (value == null) continue;
    if (!id(value)) return unavailable(block_id);
    target[key] = value;
  }
  return {
    block_id, type: kind, title, resource: target, status: label(raw.status), agent_name: label(raw.agent_name),
    reason: kind === "manual_action" ? label(raw.reason) : undefined,
    task_id: id(raw.task_id) ? raw.task_id : undefined, progress: amount(raw.progress, 100),
    duration_ms: amount(raw.duration_ms), size_bytes: amount(raw.size_bytes), content_type: label(raw.content_type),
    version: label(raw.version), node_name: label(raw.node_name), phase: label(raw.phase),
  };
}

export function parseGroupBlocks(raw: unknown): GroupMessageBlock[] {
  if (!Array.isArray(raw) || raw.length > 20) return [];
  if (raw.some(block => record(block) && block.type === "task_group" && Array.isArray(block.items) && block.items.length > 12)) return [];
  const blocks = raw.map((block, index): GroupMessageBlock => {
    const fallback = `invalid-${index}`;
    if (!record(block) || block.type !== "task_group") return parseResource(block, fallback);
    const title = label(block.title);
    if (!id(block.block_id) || !title || !Array.isArray(block.items) || !block.items.length) return unavailable(fallback);
    const items = block.items.map((item, i) => {
      const child = parseResource(item, `${fallback}-${i}`);
      return child.type === "execution_session" || child.type === "error" ? child : unavailable(child.block_id);
    });
    return { type: "task_group", block_id: block.block_id, title, items };
  });
  // The resolver addresses both top-level and nested blocks by id within one message.
  const ids = blocks.flatMap(block => block.type === "task_group"
    ? [block.block_id, ...block.items.map(item => item.block_id)] : [block.block_id]);
  return new Set(ids).size === ids.length ? blocks : [];
}

export function verifiedBlock(raw: unknown, selected: ResourceBlock, workspaceId: string, groupWorkspaceId?: string): ResourceBlock {
  const fresh = parseResource(raw, "invalid");
  if (fresh.type === "error" || selected.type !== fresh.type || selected.block_id !== fresh.block_id
    || selected.resource.id !== fresh.resource.id || selected.task_id !== fresh.task_id
    || coordinates.some(key => selected.resource[key] !== fresh.resource[key])
    || (fresh.resource.workspace_id && fresh.resource.workspace_id !== workspaceId && fresh.resource.workspace_id !== groupWorkspaceId)
    || ["archived", "deleted", "unavailable"].includes(fresh.status ?? "")) {
    throw new Error("资源不可用");
  }
  return fresh;
}
