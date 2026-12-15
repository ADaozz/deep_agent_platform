import type { NextRequest } from "next/server";
import { afterEach, expect, it, vi } from "vitest";

import { GET as groupEvents } from "@/app/api/v1/groups/[groupId]/events/route";
import { GET as runEvents } from "@/app/api/v1/runs/[runId]/events/route";

afterEach(() => vi.unstubAllGlobals());

const request = () => ({
  headers: new Headers({
    authorization: "Bearer token", "x-tenant-id": "current", cookie: "private", "last-event-id": "9",
  }),
  nextUrl: new URL("http://local.test/events?after_sequence=8"),
  signal: new AbortController().signal,
}) as NextRequest;

it("forwards only the subscription headers, cursor and cancellation signal without buffering", async () => {
  const input = request();
  const body = new ReadableStream<Uint8Array>();
  const fetcher = vi.fn().mockResolvedValue(new Response(body));
  vi.stubGlobal("fetch", fetcher);
  const response = await runEvents(input, { params: Promise.resolve({ runId: "run/name" }) });
  const [url, init] = fetcher.mock.calls[0];
  expect(url).toMatch(/\/api\/v1\/runs\/run%2Fname\/events\?after_sequence=8$/);
  expect(init.headers.get("authorization")).toBe("Bearer token");
  expect(init.headers.get("x-tenant-id")).toBe("current");
  expect(init.headers.get("last-event-id")).toBe("9");
  expect(init.headers.get("cookie")).toBeNull();
  expect(init.signal).toBe(input.signal);
  expect(init.cache).toBe("no-store");
  expect(response.body).toBe(body);
  expect(response.headers.get("x-accel-buffering")).toBe("no");
  await response.body?.cancel();
});

it("passes through a bodyless response and preserves a failed subscription's status", async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(new Response(null, {status: 204}))
    .mockResolvedValueOnce(Response.json({ detail: "denied" }, {status: 403}));
  vi.stubGlobal("fetch", fetcher);
  const params = Promise.resolve({groupId: "id"});
  const empty = await groupEvents(request(), { params });
  expect(empty.status).toBe(204);
  expect(empty.body).toBeNull();
  const denied = await groupEvents(request(), { params });
  expect(denied.status).toBe(403);
  expect(await denied.json()).toEqual({ detail: "denied" });
  expect(fetcher.mock.calls[1][1].headers.get("last-event-id")).toBeNull();
});
