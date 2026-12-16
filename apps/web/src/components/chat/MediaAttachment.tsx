"use client";

import { FileText, Film, Image as ImageIcon, X } from "lucide-react";
import React, { useEffect, useState } from "react";
import { useDialog } from "@/components/modal/ModalHost";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { VoiceNote } from "@/components/ui/voice-note";
import { segment } from "@/lib/api/transport";

import { type AuthSession, type MessageAttachment, fetchAuthorizedBlob } from "@/lib/api";

const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i;
const VIDEO_EXT_RE = /\.(mp4|mov|m4v|mkv|avi|ogv)$/i;
const AUDIO_EXT_RE = /\.(webm|ogg|mp3|m4a|wav|aac|opus)$/i;

export function isImageFile(filename: string, contentType?: string | null): boolean {
  const type = contentType?.toLowerCase() ?? "";
  return type.startsWith("image/") || IMAGE_EXT_RE.test(filename);
}

export function messageAttachments(attachments: MessageAttachment[]) {
  const images: MessageAttachment[] = [], videos: MessageAttachment[] = [];
  const audio: MessageAttachment[] = [], files: MessageAttachment[] = [];
  for (const item of attachments) {
    const type = item.content_type?.toLowerCase() ?? "";
    if (isImageFile(item.filename, item.content_type)) images.push(item);
    else if (type.startsWith("video/") || VIDEO_EXT_RE.test(item.filename)) videos.push(item);
    else if (type.startsWith("audio/") || AUDIO_EXT_RE.test(item.filename)) audio.push(item);
    else files.push(item);
  }
  return { images, videos, audio, files, hasMedia: attachments.length > files.length };
}

export function MessageMedia({ session, media, compact, accent }: {
  session: AuthSession;
  media: ReturnType<typeof messageAttachments>;
  compact?: boolean;
  accent?: string;
}) {
  return <>
    {media.images.map(a => <ImageAttachment key={a.file_id} session={session} attachment={a} />)}
    {media.videos.map(a => <VideoAttachment key={a.file_id} session={session} attachment={a} />)}
    {media.audio.map(a => <VoiceAttachment key={a.file_id} session={session} attachment={a}
      size={compact ? "sm" : "md"} accent={accent} />)}
  </>;
}

export function useAuthorizedMediaUrl(session: AuthSession | null, fileId: string, enabled = true) {
  const [result, setResult] = useState<{ session: AuthSession; fileId: string; url: string | null }>();
  useEffect(() => {
    if (!enabled || !session || !fileId) return;
    const ctrl = new AbortController();
    let url: string | null = null;
    fetchAuthorizedBlob(session, `/api/v1/files/${segment(fileId)}/content`, ctrl.signal)
      .then(({ blob }) => {
        if (ctrl.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setResult({ session, fileId, url });
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setResult({ session, fileId, url: null });
      });
    return () => {
      ctrl.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [session, fileId, enabled]);

  const url = enabled && session && result?.session === session && result.fileId === fileId ? result.url : undefined;
  return { url, failed: url === null };
}

type MediaProps = { session: AuthSession; attachment: MessageAttachment };

export function ImageAttachment({ session, attachment }: MediaProps) {
  const { url, failed } = useAuthorizedMediaUrl(session, attachment.file_id);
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

  return <PreviewImage key={url} attachment={attachment} url={url} />;
}

function PreviewImage({ attachment, url }: { attachment: MessageAttachment; url: string }) {
  const preview = useDialog();
  return (
    <>
      <button
        type="button"
        data-testid={`image-attachment-${attachment.file_id}`}
        onClick={() => void preview.open()}
        className="group relative block max-w-[320px] cursor-zoom-in overflow-hidden rounded-2xl border border-black/[0.08] bg-black/[0.03] shadow-xs transition-transform hover:scale-[1.01] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 dark:border-white/[0.1]"
      >
        <img
          src={url}
          alt={attachment.filename}
          className="block max-h-72 w-full object-cover"
        />
      </button>

      <Dialog open={preview.isOpen} onOpenChange={open => { if (!open) preview.dismiss(); }}>
        <DialogContent showCloseButton={false} onClick={preview.dismiss}
          className="h-dvh w-screen max-w-none place-items-center rounded-none bg-black/65 p-4 backdrop-blur-xs sm:max-w-none">
          <DialogTitle className="sr-only">预览图片 {attachment.filename}</DialogTitle>
          <button type="button" aria-label="关闭图片预览"
            className="absolute top-4 right-4 flex size-9 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25">
            <X className="size-5" />
          </button>
          <img src={url} alt={attachment.filename} onClick={e => e.stopPropagation()}
            className="max-h-[90dvh] max-w-[92vw] rounded-2xl object-contain shadow-2xl" />
        </DialogContent>
      </Dialog>
    </>
  );
}

export function VideoAttachment({ session, attachment }: MediaProps) {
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

function VoiceAttachment({ session, attachment, size, accent }: MediaProps & {
  size: "sm" | "md";
  accent?: string;
}) {
  const { url, failed } = useAuthorizedMediaUrl(session, attachment.file_id);
  if (failed) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-white/85 px-3 py-1.5 text-xs text-neutral-700 shadow-xs dark:bg-neutral-800 dark:text-neutral-300">
        <FileText className="size-3.5" /> {attachment.filename}
      </span>
    );
  }

  const recorded = attachment.filename.match(/^voice-(\d+)s-/);
  const fallbackDuration = recorded ? Number(recorded[1]) : undefined;

  if (!url) {
    return (
      <div
        data-testid={`voice-loading-${attachment.file_id}`}
        className="inline-flex h-12 w-64 max-w-full items-center gap-2.5 rounded-full border border-black/[0.08] bg-white px-3 text-xs text-muted-foreground shadow-xs dark:border-white/[0.1] dark:bg-[#2c2c2e]"
      >
        <span className="size-7 shrink-0 animate-pulse rounded-full bg-black/[0.08] dark:bg-white/[0.12]" />
        <span className="flex-1 truncate">语音消息加载中…</span>
      </div>
    );
  }

  return (
    <VoiceNote
      src={url}
      size={size}
      accent={accent}
      duration={fallbackDuration}
      className="w-72 max-w-full"
    />
  );
}
