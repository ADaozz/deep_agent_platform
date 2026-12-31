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
export async function* eventData(session: AuthSession, path: string, signal: AbortSignal, after = 0, onConnected?: () => void) {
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
  if (!signal.aborted) onConnected?.();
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

export function backoff(signal: AbortSignal, ms: number) {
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
    let sawEvent = false;
    try {
      for await (const data of eventData(session, path + cursor, signal, cursor)) {
        if (signal.aborted) return;
        const evt: PresentationEventEnvelope = JSON.parse(data);
        if (evt?.tenant_id !== session.tenantId || evt.run_id !== runId ||
            !Number.isSafeInteger(evt.sequence) || evt.sequence <= cursor) continue;
        sawEvent = true;
        onEvent(evt);
        cursor = evt.sequence;
        if (evt.event_type === "RunCompleted") {
          const st = typeof evt.payload?.status === "string" ? evt.payload.status.toUpperCase() : "";
          if (!st || st === "COMPLETED" || st === "FAILED" || st === "CANCELLED") return;
          waiting = st === "PAUSED" || st === "WAITING_INPUT" || st === "WAITING_APPROVAL";
        }
        if (evt.event_type === "HumanInputRequired" || evt.event_type === "ApprovalRequired") waiting = true;
        if (evt.event_type === "RunStateChanged" && typeof evt.payload.status === "string") {
          waiting = ["WAITING_INPUT", "WAITING_APPROVAL", "PAUSED"].includes(evt.payload.status);
        }
      }
      // Reset retry budget after a healthy stream segment so multi-hour runs survive transient proxy resets.
      if (sawEvent) attempt = 0;
      if (waiting || attempt >= 4) return;
    } catch (error) {
      if (signal.aborted) return;
      if (sawEvent) attempt = 0;
      if (attempt >= 4 || (error instanceof HttpError && !error.retryable)) throw error;
    }
    if (!signal.aborted) await backoff(signal, Math.min(4000, 400 * (attempt + 1)));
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
    let consecutiveFailures = 0;
    let firstAttempt = true;
    while (!signal.aborted) {
      let sawAny = false;
      try {
        const reconnect = firstAttempt ? undefined : () => onEvent({ type: "reconnected", group_id: groupId });
        firstAttempt = false;
        for await (const data of eventData(session, path, signal, 0, reconnect)) {
          if (signal.aborted) return;
          sawAny = true;
          consecutiveFailures = 0;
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
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof HttpError && !error.retryable) return;
        consecutiveFailures += 1;
      }
      if (!sawAny) consecutiveFailures += 1;
      if (signal.aborted) return;
      await backoff(signal, Math.min(15_000, 500 * Math.pow(2, Math.min(consecutiveFailures, 5))));
    }
  })().catch(() => { /* Polling remains active if group notifications disconnect. */ });
}
