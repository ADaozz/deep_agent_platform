"use client";

import { FileText } from "lucide-react";
import React, { useEffect, useState } from "react";

import { VoiceNote } from "@/components/ui/voice-note";
import { type AuthSession, type MessageAttachment, fetchAuthorizedBlob } from "@/lib/api";

export function isAudioAttachment(attachment: { content_type?: string; filename?: string }): boolean {
  if (attachment.content_type?.startsWith("audio/")) return true;
  if (attachment.filename && /\.(webm|ogg|mp3|m4a|wav|aac|opus)$/i.test(attachment.filename)) return true;
  return false;
}

export function VoiceAttachment({
  session,
  attachment,
  size = "md",
  accent,
  className,
}: {
  session: AuthSession;
  attachment: MessageAttachment;
  size?: "sm" | "md" | "lg";
  accent?: string;
  className?: string;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    fetchAuthorizedBlob(session, `/api/v1/files/${attachment.file_id}/content`)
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
  }, [session, attachment.file_id]);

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
      className={className ?? "w-72 max-w-full"}
    />
  );
}
