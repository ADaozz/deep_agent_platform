import type { NextRequest } from "next/server";

const origin = process.env.DAP_API_ORIGIN || "http://127.0.0.1:28000";

/** Forward the upstream byte stream and the downstream cancellation signal unchanged. */
export async function eventStream(request: NextRequest, resource: "runs" | "groups", id: string) {
  const resumable = resource === "runs";
  const query = resumable ? request.nextUrl.search : "";
  const url = `${origin}/api/v1/${resource}/${encodeURIComponent(id)}/events${query}`;
  const headers = new Headers({ accept: "text/event-stream", "accept-encoding": "identity" });
  for (const name of ["authorization", "x-tenant-id", ...(resumable ? ["last-event-id"] : [])]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  let upstream: Response;
  try {
    upstream = await fetch(url, { headers, cache: "no-store", signal: request.signal });
  } catch (err) {
    if (request.signal.aborted) {
      return new Response(null, { status: 499 });
    }
    const detail = err instanceof Error ? err.message : "Upstream stream unavailable";
    return Response.json({ detail }, { status: 503, headers: { "cache-control": "no-store" } });
  }
  const type = upstream.ok ? "text/event-stream; charset=utf-8" : upstream.headers.get("content-type") || "application/json";
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": type,
      "cache-control": "no-cache, no-transform",
      "x-accel-buffering": "no",
    },
  });
}
