import { readFile } from "node:fs/promises";
import path from "node:path";
import type { NextRequest } from "next/server";

export const runtime = "nodejs";

const PDFJS_ROOT = path.resolve(process.cwd(), "node_modules/pdfjs-dist");
const ALLOWED_PREFIXES = ["build/pdf.worker.min.mjs", "cmaps/", "standard_fonts/"];

function contentTypeFor(filePath: string): string {
  if (filePath.endsWith(".mjs") || filePath.endsWith(".js")) return "application/javascript; charset=utf-8";
  if (filePath.endsWith(".bcmap")) return "application/octet-stream";
  if (filePath.endsWith(".pfb") || filePath.endsWith(".ttf") || filePath.endsWith(".otf")) {
    return "application/octet-stream";
  }
  return "application/octet-stream";
}

export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ asset: string[] }> },
) {
  const { asset } = await context.params;
  const rel = asset.join("/");
  if (!rel || rel.includes("..") || rel.includes("\\")) {
    return new Response("Forbidden", { status: 403 });
  }
  if (!ALLOWED_PREFIXES.some((prefix) => rel === prefix || rel.startsWith(prefix))) {
    return new Response("Not Found", { status: 404 });
  }
  const resolved = path.resolve(PDFJS_ROOT, rel);
  if (!resolved.startsWith(PDFJS_ROOT + path.sep)) {
    return new Response("Forbidden", { status: 403 });
  }
  try {
    const bytes = await readFile(resolved);
    return new Response(bytes, {
      status: 200,
      headers: {
        "content-type": contentTypeFor(resolved),
        "cache-control": "public, max-age=86400",
      },
    });
  } catch {
    return new Response("Not Found", { status: 404 });
  }
}
