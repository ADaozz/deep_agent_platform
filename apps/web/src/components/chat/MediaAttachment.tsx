"use client";

import { FileText, Film, Image as ImageIcon, X } from "lucide-react";
import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { type AuthSession, type MessageAttachment, fetchAuthorizedBlob } from "@/lib/api";

const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i;
const VIDEO_EXT_RE = /\.(mp4|mov|m4v|mkv|avi|ogv)$/i;

export function isImageAttachment(attachment: { content_type?: string; filename?: string }): boolean {
  if (attachment.content_type?.startsWith("image/")) return true;
  if (attachment.filename && IMAGE_EXT_RE.test(attachment.filename)) return true;
  return false;
}

export function isVideoAttachment(attachment: { content_type?: string; filename?: string }): boolean {
  if (attachment.content_type?.startsWith("video/")) return true;
  if (attachment.filename && VIDEO_EXT_RE.test(attachment.filename)) return true;
  return false;
}

function useAuthorizedMediaUrl(session: AuthSession, fileId: string) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`)
      .then(({ blob }) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [session, fileId]);

  return { url, failed };
}

export function ImageAttachment({
  session,
  attachment,
}: {
  session: AuthSession;
  attachment: MessageAttachment;
}) {
  const { url, failed } = useAuthorizedMediaUrl(session, attachment.file_id);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  useEffect(() => {
    if (!lightboxOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxOpen]);

  if (failed) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-white/85 px-3 py-1.5 text-xs text-neutral-700 shadow-xs dark:bg-neutral-800 dark:text-neutral-300">
        <FileText className="size-3.5" /> {attachment.filename}
      </span>
    );
  }

  if (!url) {
    return (
      <div
        data-testid={`image-loading-${attachment.file_id}`}
        className="flex h-40 w-56 max-w-full animate-pulse items-center justify-center rounded-2xl border border-black/[0.06] bg-black/[0.04] text-muted-foreground dark:border-white/[0.08] dark:bg-white/[0.06]"
      >
        <ImageIcon className="size-6 opacity-50" />
      </div>
    );
  }

  return (
    <>
      <button
        type="button"
        data-testid={`image-attachment-${attachment.file_id}`}
        onClick={() => setLightboxOpen(true)}
        className="group relative block max-w-[320px] cursor-zoom-in overflow-hidden rounded-2xl border border-black/[0.08] bg-black/[0.03] shadow-xs transition-transform hover:scale-[1.01] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 dark:border-white/[0.1]"
      >
        <img
          src={url}
          alt={attachment.filename}
          className="block max-h-72 w-full object-cover"
        />
      </button>

      {lightboxOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            role="dialog"
            aria-label={`预览图片 ${attachment.filename}`}
            onClick={() => setLightboxOpen(false)}
            className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 p-4 backdrop-blur-xs"
          >
            <button
              type="button"
              aria-label="关闭图片预览"
              onClick={() => setLightboxOpen(false)}
              className="absolute top-4 right-4 flex size-9 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25"
            >
              <X className="size-5" />
            </button>
            <img
              src={url}
              alt={attachment.filename}
              onClick={(e) => e.stopPropagation()}
              className="max-h-[90dvh] max-w-[92vw] rounded-2xl object-contain shadow-2xl"
            />
          </div>,
          document.body,
        )}
    </>
  );
}

export function VideoAttachment({
  session,
  attachment,
}: {
  session: AuthSession;
  attachment: MessageAttachment;
}) {
  const { url, failed } = useAuthorizedMediaUrl(session, attachment.file_id);

  if (failed) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-white/85 px-3 py-1.5 text-xs text-neutral-700 shadow-xs dark:bg-neutral-800 dark:text-neutral-300">
        <Film className="size-3.5" /> {attachment.filename}
      </span>
    );
  }

  if (!url) {
    return (
      <div
        data-testid={`video-loading-${attachment.file_id}`}
        className="flex h-44 w-72 max-w-full animate-pulse items-center justify-center rounded-2xl border border-black/[0.06] bg-black/[0.04] text-muted-foreground dark:border-white/[0.08] dark:bg-white/[0.06]"
      >
        <Film className="size-6 opacity-50" />
      </div>
    );
  }

  return (
    <div
      data-testid={`video-attachment-${attachment.file_id}`}
      className="max-w-[340px] overflow-hidden rounded-2xl border border-black/[0.08] bg-black shadow-xs dark:border-white/[0.12]"
    >
      <video
        src={url}
        controls
        playsInline
        preload="metadata"
        aria-label={attachment.filename}
        className="block max-h-72 w-full bg-black object-contain"
      />
    </div>
  );
}
