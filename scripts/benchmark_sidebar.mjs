// Node 22.6+: node --experimental-strip-types scripts/benchmark_sidebar.mjs
import assert from "node:assert/strict";
import { performance } from "node:perf_hooks";
import { sidebarResources } from "../apps/web/src/lib/sidebarResources.ts";

// Same observable selection as WorkspaceApp at 0e575885. No DOM, networking or React timing.
function before({ ids, chats, groups, workflows, pins, active }) {
  const projects = ids.map((id) => [
    chats.filter((c) => c.project_id === id && c.has_messages !== false
      && !(c.title || "").startsWith("群组 · ") && !(c.title || "").startsWith("工作流 · ")),
    groups.filter((g) => !g.archived && (g.project_id === id || (g.linked_project_ids ?? []).includes(id))),
    workflows.filter((w) => !w.archived && (w.project_id === id || (w.linked_project_ids ?? []).includes(id))),
  ]);
  const pg = new Set(pins.pinnedGroupIds);
  const pw = new Set(pins.pinnedWorkflowIds);
  const hiddenGroups = new Set(groups.map((g) => g.conversation_id));
  const hiddenWorkflows = new Set(workflows.map((w) => w.source_conversation_id).filter(Boolean));
  const recent = chats.filter((c) => c.manager_kind !== "group_agent" && !hiddenGroups.has(c.conversation_id)
    && !hiddenWorkflows.has(c.conversation_id) && !(c.title || "").startsWith("群组 · ")
    && !(c.title || "").startsWith("工作流 · ") && (c.has_messages !== false || c.conversation_id === active));
  const pinnedSet = new Set(pins.pinnedConversationIds);
  const pinned = pins.pinnedConversationIds.map((id) => recent.find((c) => c.conversation_id === id)).filter(Boolean);
  return {
    projects, pinnedSet,
    pinnedGroups: groups.filter((g) => !g.archived && pg.has(g.group_id)),
    pinnedWorkflows: workflows.filter((w) => !w.archived && pw.has(w.workflow_id)),
    visibleConvs: [...pinned, ...recent.filter((c) => !pinnedSet.has(c.conversation_id))].slice(0, 15),
  };
}

function after({ ids, chats, groups, workflows, pins, active }) {
  const { projects, ...views } = sidebarResources(chats, groups, workflows, pins, active);
  return { ...views, projects: ids.map((id) => [
    projects.chats.get(id) ?? [], projects.groups.get(id) ?? [], projects.workflows.get(id) ?? [],
  ]) };
}

function workload(projects, items) {
  const list = (fn) => Array.from({ length: items }, (_, i) => fn(i));
  const ids = Array.from({ length: projects }, (_, n) => "p" + n);
  const owned = (i) => ids[i % projects];
  const linked = (i) => ({
    project_id: i % 4 ? owned(i) : null, archived: i % 9 === 3,
    linked_project_ids: [owned(i + 1), owned(i + 1), owned(i)],
  });
  const chats = list((i) => ({
    conversation_id: "c" + i, project_id: owned(i), has_messages: i % 15 !== 8,
    title: i % 13 === 5 ? "群组 · 新闻" : i % 11 === 6 ? "工作流 · 统计" : "对话" + i,
    manager_kind: i % 17 === 9 ? "group_agent" : "user",
  }));
  const groups = list((i) => ({ group_id: "g" + i, ...linked(i), conversation_id: i % 7 === 2 ? "c" + i : "gc" + i }));
  const workflows = list((i) => ({ workflow_id: "w" + i, ...linked(i), source_conversation_id: i % 5 ? null : "c" + i }));
  const pins = {
    pinnedGroupIds: ["g2", "g3", "g0"], pinnedWorkflowIds: ["w3", "w1"],
    pinnedConversationIds: ["unknown", "c4", "c8", "c0", "c1", "c2", "c3"],
  };
  return { ids, chats, groups, workflows, pins, active: "c8" };
}

for (const [projects, items] of [[4, 50], [20, 500], [200, 2000]]) {
  const input = workload(projects, items);
  assert.deepStrictEqual(after(input), before(input));
  const samples = [[], []];
  for (let i = 0; i < 35; i++) {
    for (const arm of i % 2 ? [1, 0] : [0, 1]) {
      const start = performance.now();
      const result = (arm ? after : before)(input);
      const elapsed = performance.now() - start;
      if (i >= 10) samples[arm].push(elapsed);
      assert.equal(result.projects.length, projects);
    }
  }
  const [a, b] = samples.map((t) => t.sort((x, y) => x - y)[12]);
  console.log({ projects, perKind: items, baselineMs: a.toFixed(4), indexedMs: b.toFixed(4), factor: (a / b).toFixed(2) });
}
