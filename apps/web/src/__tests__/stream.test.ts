import { afterEach, describe, expect, it, vi } from "vitest";

import { type AuthSession, type PresentationEventEnvelope, streamRunPresentationEvents } from "@/lib/api";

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
