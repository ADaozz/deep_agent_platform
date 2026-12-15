import { afterEach, describe, expect, it, vi } from "vitest";

import { type AuthSession, type PresentationEventEnvelope, streamRunPresentationEvents, subscribeGroupEvents } from "@/lib/api";

const SESSION: AuthSession = {
  token: "test-token",
  principalId: "usr_test",
  email: "test@example.com",
  displayName: "Test User",
  tenantId: "ten_test",
  workspaceId: "ws_test",
};

function envelope(sequence: number, eventType: PresentationEventEnvelope["event_type"]): PresentationEventEnvelope {
  return {
    event_id: `evt_${sequence}`,
    sequence,
    schema_version: "1.0",
    tenant_id: SESSION.tenantId,
    conversation_id: "conv_test",
    branch_id: "br_test",
    run_id: "run_test",
    event_type: eventType,
    payload: {},
    timestamp: new Date().toISOString(),
  };
}

function sseResponse(events: PresentationEventEnvelope[]): Response {
  const body = events.map((event) => `id: ${event.sequence}\ndata: ${JSON.stringify(event)}\n\n`).join("");
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SSE PresentationEvent stream", () => {
  it("reconnects from the last sequence when the stream closes before a boundary event", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(sseResponse([envelope(1, "RunStateChanged")]))
      .mockResolvedValueOnce(sseResponse([envelope(2, "RunCompleted")]));
    vi.stubGlobal("fetch", fetchMock);

    const received: number[] = [];
    await streamRunPresentationEvents(
      SESSION,
      "run_test",
      (event) => received.push(event.sequence),
      new AbortController().signal,
    );

    expect(received).toEqual([1, 2]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1][0])).toContain("after_sequence=1");
    const headers = fetchMock.mock.calls[1][1]?.headers as Record<string, string>;
    expect(headers["Last-Event-ID"]).toBe("1");
  });

  it("stops at a terminal boundary event without opening another connection", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        sseResponse([envelope(1, "ApprovalRequired"), envelope(2, "RunStateChanged")]),
      );
    vi.stubGlobal("fetch", fetchMock);

    const received: string[] = [];
    await streamRunPresentationEvents(
      SESSION,
      "run_test",
      (event) => received.push(event.event_type),
      new AbortController().signal,
    );

    expect(received).toEqual(["ApprovalRequired", "RunStateChanged"]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

function fragmented(value: string, bytes = 1): Response {
  const encoded = new TextEncoder().encode(value);
  return new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < encoded.length; i += bytes) controller.enqueue(encoded.slice(i, i + bytes));
      controller.close();
    },
  }));
}

it("decodes split Unicode, CRLF, CR, comments and multiple data lines across arbitrary reads", async () => {
  const first = { ...envelope(1, "MessageDelta"), payload: { text: "潮汐 🌊" } };
  const payload = JSON.stringify(first).replace(',"payload":', ',\r\ndata: "payload":');
  const response = fragmented(
    `: ping\r\ndata: ${payload}\r\n\r\ndata: ${JSON.stringify(envelope(2, "ThinkingDelta"))}\r\r` +
    `\n\ndata: ${JSON.stringify(envelope(3, "RunCompleted"))}\n\n`,
  );
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response));
  const received: PresentationEventEnvelope[] = [];
  await streamRunPresentationEvents(SESSION, "run_test", (e) => received.push(e), new AbortController().signal);
  expect(received.map((e) => e.sequence)).toEqual([1, 2, 3]);
  expect(received[0].payload).toEqual(first.payload);
  expect(response.body?.locked).toBe(false);
});

it("does not deliver queued events after abort and releases the stream lock", async () => {
  const request = new AbortController();
  const response = sseResponse([envelope(1, "MessageDelta"), envelope(2, "RunCompleted")]);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response));
  const received: number[] = [];
  await streamRunPresentationEvents(SESSION, "run_test", (event) => {
    received.push(event.sequence);
    request.abort();
  }, request.signal);
  expect(received).toEqual([1]);
  expect(response.body?.locked).toBe(false);
});

it("validates scope and integer sequence before advancing the cursor", async () => {
  const response = sseResponse([
    { ...envelope(5, "MessageDelta"), tenant_id: "other" },
    { ...envelope(6, "MessageDelta"), run_id: "other" },
    envelope(7.5, "MessageDelta"), envelope(2, "MessageDelta"), envelope(2, "MessageDelta"),
    envelope(1, "MessageDelta"), envelope(8, "RunCompleted"),
  ]);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response));
  const seen: number[] = [];
  await streamRunPresentationEvents(SESSION, "run_test", (e) => seen.push(e.sequence), new AbortController().signal);
  expect(seen).toEqual([2, 8]);
});

it("cancels a pending group reader and accepts only complete events for its own group", async () => {
  const request = new AbortController();
  const cancel = vi.fn();
  const response = new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(
        'data: {"type":"other","group_id":"outside"}\n\ndata: nope\n\n' +
        ': ping\r\ndata: {"group_id":"mine",\r\ndata: "type":"message","emoji":"👍"}\r\n\r\n',
      ));
    },
    cancel,
  }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response));
  const seen = vi.fn();
  subscribeGroupEvents(SESSION, "mine", seen, request.signal);
  await vi.waitFor(() => expect(seen).toHaveBeenCalledTimes(1));
  request.abort();
  await vi.waitFor(() => expect(cancel).toHaveBeenCalledOnce());
  expect(response.body?.locked).toBe(false);
  expect(seen).toHaveBeenCalledWith(expect.objectContaining({ type: "message", group_id: "mine", emoji: "👍" }));
});

it("does not keep retrying a permanently denied stream", async () => {
  const request = new AbortController();
  const fetchMock = vi.fn().mockImplementation(async () => {
    if (fetchMock.mock.calls.length > 1) request.abort();
    return new Response("forbidden", { status: 403 });
  });
  vi.stubGlobal("fetch", fetchMock);
  await expect(streamRunPresentationEvents(SESSION, "run_test", vi.fn(), request.signal)).rejects.toThrow();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
