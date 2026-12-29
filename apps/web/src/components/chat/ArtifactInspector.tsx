"use client";

import { Download, FileText, Loader2, X } from "lucide-react";
import React, { useEffect, useState } from "react";

import { DocxDocumentViewer } from "@/components/citation/viewers/DocxDocumentViewer";
import { PdfDocumentViewer } from "@/components/citation/viewers/PdfDocumentViewer";
import { GridReveal } from "@/components/ui/grid-reveal";
import {
  type ArtifactDetail,
  type ArtifactItem,
  type AuthSession,
  fetchArtifactDetail,
  fetchAuthorizedBlob,
} from "@/lib/api";

export function ArtifactInspector({
  session,
  artifact,
  compact = false,
  onClose,
}: {
  session: AuthSession;
  artifact: ArtifactItem;
  compact?: boolean;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<ArtifactDetail | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewText, setPreviewText] = useState<string | null>(null);
  const [previewPdf, setPreviewPdf] = useState<ArrayBuffer | null>(null);
  const [previewDocx, setPreviewDocx] = useState<Blob | null>(null);
  const [previewType, setPreviewType] = useState<string>("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    setLoading(true);
    setPreviewUrl(null);
    setPreviewText(null);
    setPreviewPdf(null);
    setPreviewDocx(null);

    const isDocx = artifact.filename.toLowerCase().endsWith(".docx");
    const contentEndpoint = isDocx
      ? `/api/v1/artifacts/${artifact.artifact_id}/download`
      : `/api/v1/artifacts/${artifact.artifact_id}/preview`;

    Promise.all([
      fetchArtifactDetail(session, artifact.artifact_id),
      fetchAuthorizedBlob(session, contentEndpoint),
    ])
      .then(async ([det, { blob, contentType }]) => {
        if (!active) return;
        setDetail(det);
        setPreviewType(contentType);
        if (isDocx) {
          setPreviewDocx(blob);
        } else if (contentType.startsWith("text/") || contentType.includes("json") || contentType.includes("markdown")) {
          setPreviewText(
            typeof blob.text === "function"
              ? await blob.text()
              : await new Promise<string>((resolve, reject) => {
                  const reader = new FileReader();
                  reader.onload = () => resolve(String(reader.result ?? ""));
                  reader.onerror = () => reject(reader.error);
                  reader.readAsText(blob);
                }),
          );
        } else if (contentType.includes("pdf")) {
          setPreviewPdf(
            typeof blob.arrayBuffer === "function"
              ? await blob.arrayBuffer()
              : await new Promise<ArrayBuffer>((resolve, reject) => {
                  const reader = new FileReader();
                  reader.onload = () => resolve(reader.result as ArrayBuffer);
                  reader.onerror = () => reject(reader.error);
                  reader.readAsArrayBuffer(blob);
                }),
          );
        } else {
          objectUrl = URL.createObjectURL(blob);
          setPreviewUrl(objectUrl);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [session, artifact.artifact_id, artifact.filename]);

  const handleDownload = async () => {
    const { blob } = await fetchAuthorizedBlob(session, `/api/v1/artifacts/${artifact.artifact_id}/download`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = artifact.filename;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
  };

  return (
    <aside
      data-testid="artifact-inspector"
      className={`fixed inset-y-0 right-0 z-40 flex h-full w-full flex-col border-l border-neutral-200 bg-white xl:static xl:shrink-0 dark:border-neutral-800 dark:bg-neutral-950 ${
        compact ? "max-w-md xl:w-[min(420px,34vw)]" : "max-w-xl xl:w-[min(520px,42vw)]"
      }`}
    >
      <div className="flex items-center justify-between border-b border-neutral-200 px-4 py-3 dark:border-neutral-800">
        <div className="flex min-w-0 items-center gap-2">
          <FileText className="size-4 shrink-0 text-neutral-500" />
          <span className="truncate text-sm font-medium text-neutral-900 dark:text-neutral-100">
            {artifact.filename}
          </span>
          <span className="rounded-md bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-500 dark:bg-neutral-800">
            v{detail?.latest_version ?? artifact.latest_version}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            aria-label="下载产物"
            onClick={() => void handleDownload()}
            className="flex size-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
          >
            <Download className="size-4" />
          </button>
          <button
            type="button"
            aria-label="关闭预览"
            onClick={onClose}
            className="flex size-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        {loading ? (
          <div className="flex flex-1 items-center justify-center text-sm text-neutral-500">
            <Loader2 className="mr-2 size-4 animate-spin" /> 加载预览
          </div>
        ) : previewDocx ? (
          <DocxDocumentViewer blob={previewDocx} filename={artifact.filename} />
        ) : previewPdf ? (
          <PdfDocumentViewer data={previewPdf} filename={artifact.filename} />
        ) : previewText !== null ? (
          <div className="flex-1 overflow-auto p-4">
            <pre className="whitespace-pre-wrap break-words rounded-xl bg-neutral-50 p-4 font-mono text-xs leading-relaxed text-neutral-800 dark:bg-neutral-900 dark:text-neutral-200">
              {previewText}
            </pre>
          </div>
        ) : previewUrl && previewType.startsWith("image/") ? (
          <div className="flex-1 overflow-auto p-4">
            <GridReveal
              src={previewUrl}
              alt={artifact.filename}
              aspect={4 / 3}
              estimatedDuration={900}
              className="border border-neutral-200 bg-neutral-100 dark:border-neutral-800 dark:bg-neutral-900"
            />
          </div>
        ) : (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-sm text-neutral-500">
            <span>暂不支持此格式在线预览</span>
            <button
              type="button"
              onClick={() => void handleDownload()}
              className="rounded-xl bg-neutral-900 px-3.5 py-1.5 text-xs font-medium text-white dark:bg-neutral-100 dark:text-neutral-900"
            >
              下载文件
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}
