import type { NextRequest } from "next/server";

import { eventStream } from "../../../eventStream";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(request: NextRequest, context: { params: Promise<{ runId: string }> }) {
  return eventStream(request, "runs", (await context.params).runId);
}
