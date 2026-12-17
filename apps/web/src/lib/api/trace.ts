import { type AuthSession, apiClient, segment } from "./transport";
import { type PresentationEventEnvelope } from "./events";
import { type FileDiffSummary, type RunTraceCommandItem } from "./conversations";

export interface TokenUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  reasoning_tokens?: number;
}

export interface SearchSourceRef {
  id: string;
  kind: "file" | "web";
  title: string;
  url?: string;
  file_id?: string | null;
  version_id?: string | null;
  location?: string | null;
  snippet?: string | null;
  favicon?: string | null;
}

export interface RunTraceStep {
  kind: "step";
  step_id?: string;
  tool_name?: string;
  sequence: number;
  summary: string;
  phase: string;
  active: boolean;
  duration_ms?: number | null;
  file_diffs?: FileDiffSummary[];
  commands?: RunTraceCommandItem[];
}

export interface RunTraceSearch {
  kind: "search";
  sequence: number;
  search_id: string;
  search_kind: "file" | "web";
  status: "searching" | "done" | "error" | "cancelled";
  summary: string;
  phase: string;
  source_refs: SearchSourceRef[];
  source_count: number;
  active: boolean;
  duration_ms?: number | null;
}

export interface RunTraceThinking {
  kind: "thinking";
  round: number;
  sequence: number;
  text: string;
  active: boolean;
  duration_ms?: number | null;
}

export type RunTraceItem = RunTraceStep | RunTraceThinking | RunTraceSearch;

function mergeSearchSources(existing: SearchSourceRef[], incoming: SearchSourceRef[]): SearchSourceRef[] {
  const seen = new Set<string>();
  const out: SearchSourceRef[] = [];
  for (const ref of [...existing, ...incoming]) {
    if (!ref?.id || seen.has(ref.id)) continue;
    seen.add(ref.id);
    out.push(ref);
    if (out.length >= 20) break;
  }
  return out;
}

function closeActiveThinking(items: RunTraceItem[], exceptIndex = -1): RunTraceItem[] {
  let changed = false;
  const next = items.map((item, idx) => {
    if (idx !== exceptIndex && item.kind === "thinking" && item.active) {
      changed = true;
      return { ...item, active: false };
    }
    return item;
  });
  return changed ? next : items;
}

function findLastThinkingIndex(items: RunTraceItem[], round: number): number {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i];
    if (item.kind === "thinking" && item.round === round) {
      return i;
    }
  }
  return -1;
}

/** Apply a single live PresentationEvent to the chronological RunTrace timeline. */
export function applyPresentationEventToTrace(
  items: RunTraceItem[],
  evt: PresentationEventEnvelope,
): RunTraceItem[] {
  if (evt.event_type === "RunStateChanged") {
    const status = String(evt.payload.status ?? "").toUpperCase();
    if (status === "PAUSED" || status === "FAILED" || status === "CANCELLED" || status === "COMPLETED") {
      return closeActiveThinking(items);
    }
    return items;
  }

  if (evt.event_type === "ThinkingDelta") {
    const round = Number(evt.payload.round ?? 1) || 1;
    const text = String(evt.payload.text ?? "");
    const didReset = Boolean(evt.payload.reset);
    const done = Boolean(evt.payload.done);
    const rawDur = evt.payload.duration_ms;
    const durationMs = typeof rawDur === "number" && Number.isFinite(rawDur) && rawDur >= 0 ? rawDur : undefined;
    const idx = findLastThinkingIndex(items, round);
    const existing = idx !== -1 ? (items[idx] as RunTraceThinking) : null;

    if (didReset) {
      if (existing === null) {
        const closed = closeActiveThinking(items);
        const created: RunTraceThinking = {
          kind: "thinking",
          round,
          sequence: evt.sequence,
          text,
          active: !done,
          ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
        };
        return [...closed, created].slice(-60);
      }
      const copy = closeActiveThinking(items, idx).slice();
      copy[idx] = {
        kind: "thinking",
        round,
        sequence: existing.sequence,
        text,
        active: !done,
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      };
      return copy;
    }

    if (existing !== null && existing.active) {
      const nextText = existing.text + text;
      const nextActive = done ? false : text ? true : existing.active;
      const nextDur = durationMs ?? existing.duration_ms;
      if (nextText === existing.text && nextActive === existing.active && nextDur === existing.duration_ms) {
        return items;
      }
      const copy = items.slice();
      copy[idx] = {
        ...existing,
        text: nextText,
        active: nextActive,
        ...(nextDur !== undefined ? { duration_ms: nextDur } : {}),
      };
      return copy;
    }

    if (!text) return items;
    const closed = closeActiveThinking(items);
    const created: RunTraceThinking = {
      kind: "thinking",
      round,
      sequence: evt.sequence,
      text,
      active: !done,
      ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
    };
    return [...closed, created].slice(-60);
  }

  if (evt.event_type === "ActivitySummaryUpdated") {
    const summary = String(evt.payload.summary ?? "").trim();
    if (!summary) return items;
    const phase = String(evt.payload.phase ?? "");
    const active = Boolean(evt.payload.active);
    const baseItems = active ? closeActiveThinking(items) : items;
    const rawDur = evt.payload.duration_ms;
    const durationMs = typeof rawDur === "number" && Number.isFinite(rawDur) && rawDur >= 0 ? rawDur : undefined;
    const searchId = String(evt.payload.search_id ?? "").trim();
    if (searchId) {
      const searchKind: "file" | "web" = evt.payload.search_kind === "web" ? "web" : "file";
      const rawStatus = String(evt.payload.status ?? (active ? "searching" : "done"));
      const status: RunTraceSearch["status"] =
        rawStatus === "searching" || rawStatus === "error" || rawStatus === "cancelled" ? rawStatus : "done";
      const incomingRefs = Array.isArray(evt.payload.source_refs)
        ? (evt.payload.source_refs as SearchSourceRef[])
        : [];
      const sourceCount = Number(evt.payload.source_count ?? incomingRefs.length) || incomingRefs.length;
      const copy = baseItems.map((item) => ({ ...item }));
      const idx = copy.findIndex((item) => item.kind === "search" && item.search_id === searchId);
      if (idx !== -1) {
        const prev = copy[idx] as RunTraceSearch;
        const merged = mergeSearchSources(prev.source_refs ?? [], incomingRefs);
        copy[idx] = {
          ...prev,
          summary,
          status,
          active,
          source_refs: merged,
          source_count: Math.max(sourceCount, merged.length),
          ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
        };
        return copy;
      }
      copy.push({
        kind: "search",
        sequence: evt.sequence,
        search_id: searchId,
        search_kind: searchKind,
        status,
        summary,
        phase: phase || "searching",
        source_refs: incomingRefs,
        source_count: Math.max(sourceCount, incomingRefs.length),
        active,
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      });
      return copy.slice(-60);
    }
    const copy = baseItems.map((item) => ({ ...item }));
    const stepId = String(evt.payload.step_id ?? "").trim();
    const toolName = String(evt.payload.tool_name ?? "").trim() || undefined;
    const fileDiffs = Array.isArray(evt.payload.file_diffs)
      ? (evt.payload.file_diffs as FileDiffSummary[])
      : undefined;
    const commands = Array.isArray(evt.payload.commands)
      ? (evt.payload.commands as RunTraceCommandItem[])
      : undefined;

    if (stepId) {
      const idx = copy.findIndex((item) => item.kind === "step" && item.step_id === stepId);
      if (idx !== -1) {
        const prev = copy[idx] as RunTraceStep;
        copy[idx] = {
          ...prev,
          summary,
          phase: phase || prev.phase,
          active,
          ...(fileDiffs !== undefined ? { file_diffs: fileDiffs } : {}),
          ...(commands !== undefined ? { commands } : {}),
          ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
        };
        return copy;
      }
      copy.push({
        kind: "step",
        step_id: stepId,
        tool_name: toolName,
        sequence: evt.sequence,
        summary,
        phase,
        active,
        ...(fileDiffs ? { file_diffs: fileDiffs } : {}),
        ...(commands ? { commands } : {}),
        ...(durationMs !== undefined ? { duration_ms: durationMs } : {}),
      });
      return copy.slice(-60);
    }

    if (!active) {
      for (let i = copy.length - 1; i >= 0; i -= 1) {
        const prev = copy[i];
        if (prev.kind === "step" && !prev.step_id && prev.phase === phase && prev.active) {
          prev.summary = summary;
          prev.active = false;
          if (fileDiffs) prev.file_diffs = fileDiffs;
          return copy;
        }
      }
    }
    const tail = copy.at(-1);
    if (tail && tail.kind === "step" && !tail.step_id && tail.summary === summary) {
      tail.active = active;
      return copy;
    }
    copy.push({
      kind: "step",
      sequence: evt.sequence,
      summary,
      phase,
      active,
      ...(fileDiffs ? { file_diffs: fileDiffs } : {}),
    });
    return copy.slice(-60);
  }

  return items;
}

export interface RunTraceDetail {
  run_id: string;
  status: string;
  duration_ms?: number | null;
  usage?: TokenUsage | null;
  items: RunTraceItem[];
}

/** Fetch chronological Level-1 trace items + elapsed duration & usage without MessageDeltas. */
export async function fetchRunTraceDetail(session: AuthSession, runId: string): Promise<RunTraceDetail> {
  const data = await apiClient(session).get<Partial<RunTraceDetail>>(`/runs/${segment(runId)}/trace`);
  return {
    run_id: data.run_id ?? runId,
    status: data.status ?? "COMPLETED",
    duration_ms: typeof data.duration_ms === "number" ? data.duration_ms : null,
    usage: data.usage ?? null,
    items: Array.isArray(data.items) ? data.items : [],
  };
}

/** Fetch chronological Level-1 trace items (steps + collapsible thinking) without MessageDeltas. */
export async function fetchRunTrace(session: AuthSession, runId: string): Promise<RunTraceItem[]> {
  const detail = await fetchRunTraceDetail(session, runId);
  return detail.items;
}
