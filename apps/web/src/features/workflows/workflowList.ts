import type { WorkflowExternalUsage, WorkflowListItem } from "@/lib/api";

export const workflowTabs = {
  all: "全部",
  external: "外部调用",
  running: "外部运行",
  unused: "无外部调用",
  active: "进行中",
  failed: "最近失败",
  archived: "已归档",
};

export type WorkflowTab = keyof typeof workflowTabs;
export const workflowTabIds = Object.keys(workflowTabs) as WorkflowTab[];
export type WorkflowSort = "updated_desc" | "latest_run_at" | "name_asc";

export const defaultFacets = { publication: "", application: "", environment: "", version: "", schedule: "" };
export interface WorkflowSelection {
  query: string;
  tab: WorkflowTab;
  scope: string;
  sort: WorkflowSort;
  facets: typeof defaultFacets;
}

export function applicationLabel(call: WorkflowExternalUsage) {
  return call.application_name || call.application_id || "未绑定应用";
}

export function environmentLabel(env: string) {
  if (env === "prod") return "生产环境";
  if (env === "test") return "测试环境";
  return env;
}

export function callVersion(call: WorkflowExternalUsage) {
  return call.version_num === null ? "版本未知" : `v${call.version_num}`;
}

export function isOtherVersion(wf: Pick<WorkflowListItem, "published_version_id">, call: WorkflowExternalUsage) {
  return Boolean(wf.published_version_id && call.version_id && wf.published_version_id !== call.version_id);
}

export function workflowChoices(workflows: WorkflowListItem[]) {
  const applications = new Map<string, string>();
  const environments = new Set<string>();
  const versions = new Set<string>();
  for (const wf of workflows) {
    for (const call of wf.external_usage) {
      applications.set(call.application_id ?? "unbound", applicationLabel(call));
      environments.add(call.environment);
      versions.add(callVersion(call));
    }
  }
  const labels = new Map<string, number>();
  for (const name of applications.values()) labels.set(name, (labels.get(name) ?? 0) + 1);
  return {
    application: Array.from(applications, ([value, label]) => ({
      value, label, description: labels.get(label) === 1 ? undefined : value,
    })),
    environment: Array.from(environments, value => ({ value, label: environmentLabel(value) })),
    version: [...versions].sort((a, b) => b.localeCompare(a, "zh-CN", { numeric: true }))
      .map(value => ({ value, label: value })),
  };
}

export function workflowSummary(workflows: WorkflowListItem[]) {
  const scope = workflows.filter(wf => !wf.archived);
  const draft = scope.filter(wf => wf.publication_state === "draft").length;
  const changed = scope.filter(wf => wf.publication_state === "changed").length;
  return `共 ${scope.length} 个工作流 · 草稿 ${draft} · 已发布 ${scope.length - draft}` +
    (changed ? `（其中 ${changed} 个有未发布更改）` : "");
}

export function workflowList(
  workflows: WorkflowListItem[],
  { tab, query, facets, sort }: WorkflowSelection,
  pinned: ReadonlySet<string>,
) {
  const q = query.trim().toLowerCase();
  const counts = { all: 0, external: 0, running: 0, unused: 0, active: 0, failed: 0, archived: 0 };
  const rows = [];
  for (const wf of workflows) {
    if (facets.publication === "published" && wf.publication_state === "draft") continue;
    if (facets.publication === "draft" && wf.publication_state !== "draft") continue;
    if (facets.publication === "changed" && wf.publication_state !== "changed") continue;
    if (facets.schedule && wf.schedule_status !== facets.schedule) continue;

    const matchesWorkflow = `${wf.name} ${wf.description}`.toLowerCase().includes(q);
    const matchCall = !matchesWorkflow || Boolean(facets.application || facets.environment || facets.version);
    let calls = wf.external_usage;
    if (matchCall) {
      calls = calls.filter(call => {
        if (facets.application && (call.application_id ?? "unbound") !== facets.application) return false;
        if (facets.environment && call.environment !== facets.environment) return false;
        if (facets.version === "current") {
          if (!call.version_id || call.version_id !== wf.published_version_id) return false;
        } else if (facets.version === "other") {
          if (!isOtherVersion(wf, call)) return false;
        } else if (facets.version && facets.version !== callVersion(call)) return false;
        return matchesWorkflow || applicationLabel(call).toLowerCase().includes(q);
      });
      if (!calls.length) continue;
    }

    const running = calls.some(call => call.active_count > 0);
    const active = matchCall ? running : Boolean(wf.active_run_count || wf.waiting_human_count);
    const failed = matchCall
      ? calls.some(call => call.latest_status === "FAILED")
      : wf.latest_run_status === "FAILED";
    const matches = {
      all: !wf.archived,
      external: !wf.archived && calls.length > 0,
      running: !wf.archived && running,
      unused: !wf.archived && !calls.length,
      active: !wf.archived && active,
      failed: !wf.archived && failed,
      archived: wf.archived,
    };
    for (const key of workflowTabIds) {
      if (matches[key]) counts[key]++;
    }
    if (!matches[tab]) continue;
    if (tab === "running" || (matchCall && tab === "active")) calls = calls.filter(call => call.active_count > 0);
    if (matchCall && tab === "failed") calls = calls.filter(call => call.latest_status === "FAILED");
    const externalOnly = matchCall || tab === "external" || tab === "running";
    const latestAt = externalOnly
      ? calls.reduce((latest, call) =>
          Date.parse(call.latest_at) > Date.parse(latest.latest_at) ? call : latest
        ).latest_at
      : wf.latest_run_at;
    rows.push({ wf, calls, running, active, externalOnly, latestAt });
  }

  rows.sort((a, b) => {
    if (a.running !== b.running) return a.running ? -1 : 1;
    if (tab !== "archived") {
      const pin = Number(pinned.has(b.wf.workflow_id)) - Number(pinned.has(a.wf.workflow_id));
      if (pin) return pin;
      if (a.active !== b.active) return a.active ? -1 : 1;
    }
    if (sort === "name_asc") return a.wf.name.localeCompare(b.wf.name, "zh-CN");
    if (sort === "latest_run_at") {
      const recent = (Date.parse(b.latestAt ?? "") || 0) - (Date.parse(a.latestAt ?? "") || 0);
      if (recent) return recent;
    }
    return Date.parse(b.wf.updated_at) - Date.parse(a.wf.updated_at);
  });
  return { rows, counts };
}
