"use client";

import {
  Download,
  Eye,
  FileAudio,
  FileCode2,
  FileSpreadsheet,
  FileText,
  FileVideo,
  Image as ImageIcon,
  MessageSquarePlus,
  Presentation,
  Trash2,
  Users,
} from "lucide-react";
import React, { useState } from "react";

import { isImageFile, useAuthorizedMediaUrl } from "@/components/chat/MediaAttachment";
import { CollectionRow } from "@/components/ui/collection-list";
import { ListRowActionMenu } from "@/components/ui/list-row-action-menu";
import {
  type AuthSession,
  type IndexedDocument,
  type LibraryFile,
  fetchAuthorizedBlob,
} from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";
import {
  AUDIO_EXTS,
  classifyLibraryFile,
  fileExtension,
  fileSourceLabel,
  fileTypeLabel,
  formatFileSize,
} from "./fileTypeMeta";

function fileLeadingBadge(file: LibraryFile) {
  const cat = classifyLibraryFile(file);
  const ext = fileExtension(file.filename);
  if (cat === "spreadsheet") {
    return (
      <span className="flex size-9 items-center justify-center rounded-xl bg-emerald-500/10 text-emerald-600 dark:text-emerald-400">
        <FileSpreadsheet className="size-4" />
      </span>
    );
  }
  if (cat === "presentation") {
    return (
      <span className="flex size-9 items-center justify-center rounded-xl bg-amber-500/10 text-amber-600 dark:text-amber-400">
        <Presentation className="size-4" />
      </span>
    );
  }
  if (cat === "media") {
    return AUDIO_EXTS.has(ext) ? (
      <span className="flex size-9 items-center justify-center rounded-xl bg-indigo-500/10 text-indigo-600 dark:text-indigo-400">
        <FileAudio className="size-4" />
      </span>
    ) : (
      <span className="flex size-9 items-center justify-center rounded-xl bg-pink-500/10 text-pink-600 dark:text-pink-400">
        <FileVideo className="size-4" />
      </span>
    );
  }
  if (cat === "code") {
    return (
      <span className="flex size-9 items-center justify-center rounded-xl bg-violet-500/10 text-violet-600 dark:text-violet-400">
        <FileCode2 className="size-4" />
      </span>
    );
  }
  if (ext === "pdf") {
    return (
      <span className="flex size-9 items-center justify-center rounded-xl bg-rose-500/10 text-rose-600 dark:text-rose-400">
        <FileText className="size-4" />
      </span>
    );
  }
  return (
    <span className="flex size-9 items-center justify-center rounded-xl bg-foreground/[0.05] text-foreground/75">
      <FileText className="size-4" />
    </span>
  );
}

export interface LibraryFileRowProps {
  session: AuthSession | null;
  file: LibraryFile;
  projectName?: string | null;
  indexStatus?: IndexedDocument | null;
  active?: boolean;
  deleting: boolean;
  onPreviewDocument: (file: LibraryFile) => void;
  onAddToConversation?: (file: LibraryFile) => void;
  onAddToGroup?: (file: LibraryFile) => void;
  onDelete: (file: LibraryFile) => void;
}

export function LibraryFileRow({
  session,
  file,
  projectName,
  indexStatus,
  active = false,
  deleting,
  onPreviewDocument,
  onAddToConversation,
  onAddToGroup,
  onDelete,
}: LibraryFileRowProps) {
  const image = isImageFile(file.filename, file.content_type);
  const { url: imageUrl } = useAuthorizedMediaUrl(session, file.file_id, image);
  const [menuOpen, setMenuOpen] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const handleDownload = async () => {
    if (!session || downloading) return;
    setDownloading(true);
    try {
      const { blob } = await fetchAuthorizedBlob(
        session,
        `/api/v1/files/${encodeURIComponent(file.file_id)}/content`,
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = file.filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      setDownloading(false);
    }
  };

  const timeLabel = formatRelativeActivity(file.created_at);
  const sizeLabel = formatFileSize(file.size_bytes);
  const typeLabel = fileTypeLabel(file);
  const sourceLabel = fileSourceLabel(file.source);

  const leading = image ? (
    imageUrl ? (
      <img
        src={imageUrl}
        alt={file.filename}
        data-testid={`library-file-thumb-${file.file_id}`}
        className="size-9 rounded-xl border border-border/60 bg-muted/40 object-cover"
      />
    ) : (
      <span className="flex size-9 items-center justify-center rounded-xl bg-sky-500/10 text-sky-600 dark:text-sky-400">
        <ImageIcon className="size-4" />
      </span>
    )
  ) : (
    fileLeadingBadge(file)
  );

  return (
    <CollectionRow
      testId={`library-file-row-${file.file_id}`}
      role="button"
      tabIndex={0}
      active={active || menuOpen}
      onClick={() => onPreviewDocument(file)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onPreviewDocument(file);
        }
      }}
      leading={leading}
      trailing={
        <div className="text-right">
          <div className="text-xs tabular-nums text-muted-foreground">{sizeLabel}</div>
          {timeLabel && (
            <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground/65">{timeLabel}</div>
          )}
        </div>
      }
      actions={
        <ListRowActionMenu
          itemId={file.file_id}
          itemName={file.filename}
          itemLabel="文件"
          disabled={deleting}
          onMenuOpenChange={setMenuOpen}
          customActions={[
            {
              id: "preview",
              label: "预览",
              icon: <Eye className="size-4" />,
              onSelect: () => onPreviewDocument(file),
            },
            ...(onAddToConversation
              ? [
                  {
                    id: "add-to-conversation",
                    label: "添加到对话",
                    icon: <MessageSquarePlus className="size-4" />,
                    onSelect: () => onAddToConversation(file),
                  },
                ]
              : []),
            ...(onAddToGroup
              ? [
                  {
                    id: "add-to-group",
                    label: "添加到群聊",
                    icon: <Users className="size-4" />,
                    onSelect: () => onAddToGroup(file),
                  },
                ]
              : []),
            {
              id: "download",
              label: downloading ? "下载中…" : "下载原件",
              icon: <Download className="size-4" />,
              disabled: downloading,
              onSelect: () => void handleDownload(),
            },
            {
              id: "delete",
              label: "删除",
              icon: <Trash2 className="size-4" />,
              danger: true,
              disabled: deleting,
              onSelect: () => onDelete(file),
            },
          ]}
        />
      }
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="truncate text-[15px] font-medium text-foreground" title={file.filename}>
          {file.filename}
        </span>
        <span className="shrink-0 rounded-md bg-foreground/[0.06] px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
          {sourceLabel}
        </span>
        {projectName && (
          <span className="shrink-0 rounded-md border border-border/70 px-1.5 py-0.5 text-[10px] text-muted-foreground">
            项目 · {projectName}
          </span>
        )}
        {indexStatus && indexStatus.state === "parsing" && (
          <span className="text-[11px] text-sky-600 dark:text-sky-400">解析中…</span>
        )}
        {indexStatus && (indexStatus.state === "unreadable" || indexStatus.state === "interrupted") && (
          <span className="text-[11px] text-rose-600 dark:text-rose-400">解析失败</span>
        )}
      </div>
      <p className="mt-0.5 truncate text-xs text-muted-foreground">
        {typeLabel}
        <span className="sm:hidden"> · {sizeLabel}{timeLabel ? ` · ${timeLabel}` : ""}</span>
        {indexStatus?.indexed && indexStatus.chunks > 0 ? ` · 已索引 ${indexStatus.chunks} 段` : ""}
      </p>
    </CollectionRow>
  );
}
