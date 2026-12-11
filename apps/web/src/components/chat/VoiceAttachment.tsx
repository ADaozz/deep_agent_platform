"use client";

import { FileText } from "lucide-react";
import React, { useEffect, useState } from "react";

import { VoiceNote } from "@/components/ui/voice-note";
import { type AuthSession, type MessageAttachment, fetchAuthorizedBlob } from "@/lib/api";

export function VoiceAttachment({
  session,
  attachment,
}: {
  session: AuthSession;
  attachment: MessageAttachment;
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
      <span className="inline-flex items-center gap-1 rounded-lg bg-white/80 px-2 py-0.5 text-xs text-neutral-700 dark:bg-neutral-900 dark:text-neutral-300">
        <FileText className="size-3" /> {attachment.filename}
      </span>
    );
  }

  if (!url) {
    return <span className="text-xs text-neutral-500">语音消息加载中</span>;
  }

  const recorded = attachment.filename.match(/^voice-(\d+)s-/);
  return (
    <VoiceNote
      src={url}
      size="sm"
      duration={recorded ? Number(recorded[1]) : undefined}
      className="w-64 max-w-full ring-1 ring-black/[0.04] dark:ring-white/[0.08]"
    />
  );
}
