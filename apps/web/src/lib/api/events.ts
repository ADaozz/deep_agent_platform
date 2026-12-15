import { API_BASE, authHeaders, type AuthSession, HttpError, request } from "./transport";

export interface PresentationEventEnvelope {
  event_id: string;
  sequence: number;
  schema_version: string;
  tenant_id: string;
  conversation_id: string;
  branch_id: string;
  run_id: string;
  event_type:
    | "MessageDelta"
    | "ThinkingDelta"
    | "ActivitySummaryUpdated"
    | "ArtifactAvailable"
    | "ApprovalRequired"
    | "HumanInputRequired"
    | "BranchUpdated"
    | "WorkflowNodeUpdated"
    | "RunStateChanged"
    | "RunCompleted";
  payload: Record<string, unknown>;
  timestamp: string;
}

/** Feed only completed SSE data fields to the consumer. A partial frame is retried on reconnect. */
async function* eventData(session: AuthSession, path: string, signal: AbortSignal, after = 0) {
  const response = await request(API_BASE + path, {
    headers: {
      ...authHeaders(session),
      Accept: "text/event-stream",
      ...(after > 0 ? { "Last-Event-ID": String(after) } : {}),
    },
    signal,
  });
  if (!response.body) throw new Error("Empty event stream");
  const reader = response.body.getReader();
  const cancel = () => { void reader.cancel().catch(() => {}); };
  const decoder = new TextDecoder();
  let partial = "";
  let endedCR = false;
  const fields: string[] = [];
  signal.addEventListener("abort", cancel, { once: true });
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (done || signal.aborted) break;
      let chunk = decoder.decode(value, { stream: true });
      if (!chunk) continue;
      if (endedCR && chunk.startsWith("\n")) chunk = chunk.slice(1);
      endedCR = chunk.endsWith("\r");
      const lines = chunk.split(/\r\n?|\n/);
      lines[0] = partial + lines[0];
      partial = lines.pop()!;
      for (const line of lines) {
        if (signal.aborted) return;
        if (line === "" && fields.length) {
          yield fields.join("\n");
          fields.length = 0;
        } else if (line === "data" || line.startsWith("data:")) {
          fields.push(line.slice(line[5] === " " ? 6 : 5));
        }
      }
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    cancel();
    reader.releaseLock();
  }
}

function backoff(signal: AbortSignal, ms: number) {
  return new Promise<void>((resolve) => {
    function finish() {
      signal.removeEventListener("abort", finish);
      clearTimeout(timer);
      resolve();
    }
    const timer = setTimeout(finish, ms);
    signal.addEventListener("abort", finish, { once: true });
  });
}

export async function streamRunPresentationEvents(
  session: AuthSession,
  runId: string,
  onEvent: (event: PresentationEventEnvelope) => void,
  signal: AbortSignal,
  initialAfterSequence = 0,
): Promise<void> {
  let cursor = initialAfterSequence;
  const path = `/runs/${encodeURIComponent(runId)}/events?after_sequence=`;
  for (let attempt = 0; !signal.aborted; attempt++) {
    let waiting = false;
    try {
      for await (const data of eventData(session, path + cursor, signal, cursor)) {
        if (signal.aborted) return;
        const evt: PresentationEventEnvelope = JSON.parse(data);
        if (evt?.tenant_id !== session.tenantId || evt.run_id !== runId ||
            !Number.isSafeInteger(evt.sequence) || evt.sequence <= cursor) continue;
        onEvent(evt);
        cursor = evt.sequence;
        if (evt.event_type === "RunCompleted") return;
        if (evt.event_type === "HumanInputRequired" || evt.event_type === "ApprovalRequired") waiting = true;
        if (evt.event_type === "RunStateChanged" && typeof evt.payload.status === "string") {
          waiting = ["WAITING_INPUT", "WAITING_APPROVAL", "PAUSED"].includes(evt.payload.status);
        }
      }
      // A decision may have just been submitted while the worker still reports a waiting state.
      if (waiting || attempt >= 4) return;
    } catch (error) {
      if (signal.aborted) return;
      if (attempt >= 4 || (error instanceof HttpError && !error.retryable)) throw error;
    }
    if (!signal.aborted) await backoff(signal, 400 * (attempt + 1));
  }
}

interface GroupEvent {
  type: string;
  group_id: string;
  node_id?: string;
  emoji?: string;
}

export function subscribeGroupEvents(
  session: AuthSession,
  groupId: string,
  onEvent: (event: GroupEvent) => void,
  signal: AbortSignal,
): void {
  if (signal.aborted) return;
  void (async () => {
    const path = `/groups/${encodeURIComponent(groupId)}/events`;
    for await (const data of eventData(session, path, signal)) {
      if (signal.aborted) return;
      let event: GroupEvent;
      try {
        event = JSON.parse(data);
      } catch {
        continue;
      }
      if (event?.type && (!event.group_id || event.group_id === groupId)) {
        onEvent({ type: event.type, group_id: groupId, node_id: event.node_id, emoji: event.emoji });
      }
    }
  })().catch(() => { /* Polling remains active if group notifications disconnect. */ });
}
