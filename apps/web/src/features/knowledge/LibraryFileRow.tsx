"use client";

import { Download, Eye, FileText, Image as ImageIcon, Trash2, X } from "lucide-react";
import React, { useState } from "react";

import { isImageFile, useAuthorizedMediaUrl } from "@/components/chat/MediaAttachment";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import type { AuthSession, LibraryFile } from "@/lib/api";

export interface LibraryFileRowProps {
  session: AuthSession | null;
  file: LibraryFile;
  active?: boolean;
  deleting: boolean;
  onPreviewDocument: (file: LibraryFile) => void;
  onDelete: (file: LibraryFile) => void;
}

export function LibraryFileRow({
  session,
  file,
  active = false,
  deleting,
  onPreviewDocument,
  onDelete,
}: LibraryFileRowProps) {
  const image = isImageFile(file.filename, file.content_type);
  const { url: imageUrl } = useAuthorizedMediaUrl(session, file.file_id, image);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  const handleOpenPreview = () => {
    if (image && imageUrl) {
      setLightboxOpen(true);
    } else {
      onPreviewDocument(file);
    }
  };

  return (
    <>
      <div
        data-testid={`library-file-row-${file.file_id}`}
        className={`group/row flex items-center justify-between gap-3 px-4 py-2.5 text-sm transition-colors first:rounded-t-2xl last:rounded-b-2xl ${
          active ? "bg-foreground/[0.05]" : "hover:bg-foreground/[0.03]"
        }`}
      >
        <button
          type="button"
          onClick={handleOpenPreview}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 py-0.5 text-left focus-visible:outline-none"
        >
          {image ? (
            imageUrl ? (
              <img
                src={imageUrl}
                alt={file.filename}
                data-testid={`library-file-thumb-${file.file_id}`}
                className="size-8 shrink-0 rounded-lg border border-border/70 bg-muted/40 object-cover"
              />
            ) : (
              <span className="flex size-8 shrink-0 items-center justify-center rounded-lg border border-border/60 bg-muted/40 text-neutral-400">
                <ImageIcon className="size-4" />
              </span>
            )
          ) : (
            <FileText className="size-4 shrink-0 text-neutral-400" />
          )}
          <span className="truncate font-medium" title={file.filename}>
            {file.filename}
          </span>
          <span className="shrink-0 whitespace-nowrap text-xs text-muted-foreground">
            {Math.max(1, Math.round(file.size_bytes / 1024))} KB
          </span>
        </button>

        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            aria-label={`预览 ${file.filename}`}
            title="预览"
            onClick={handleOpenPreview}
            className="shrink-0 cursor-pointer rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Eye className="size-4" />
          </button>
          <button
            type="button"
            aria-label={`删除 ${file.filename}`}
            title="删除"
            disabled={deleting}
            onClick={() => onDelete(file)}
            className="shrink-0 cursor-pointer rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-destructive disabled:opacity-40"
          >
            <Trash2 className="size-4" />
          </button>
        </div>
      </div>

      {image && imageUrl && (
        <Dialog open={lightboxOpen} onOpenChange={setLightboxOpen}>
          <DialogContent
            showCloseButton={false}
            onClick={() => setLightboxOpen(false)}
            data-testid={`library-image-lightbox-${file.file_id}`}
            className="h-dvh w-screen max-w-none place-items-center rounded-none bg-black/70 p-4 backdrop-blur-xs sm:max-w-none"
          >
            <DialogTitle className="sr-only">预览图片 {file.filename}</DialogTitle>
            <div
              className="absolute top-4 right-4 left-4 flex items-center justify-between gap-3"
              onClick={(e) => e.stopPropagation()}
            >
              <span className="truncate rounded-full bg-black/45 px-3 py-1 text-xs font-medium text-white/95">
                {file.filename}
              </span>
              <div className="flex items-center gap-2">
                <a
                  href={imageUrl}
                  download={file.filename}
                  aria-label={`下载 ${file.filename}`}
                  title="下载原图"
                  className="flex size-9 items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25"
                >
                  <Download className="size-4" />
                </a>
                <button
                  type="button"
                  aria-label="关闭图片预览"
                  onClick={() => setLightboxOpen(false)}
                  className="flex size-9 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25"
                >
                  <X className="size-5" />
                </button>
              </div>
            </div>
            <img
              src={imageUrl}
              alt={file.filename}
              onClick={(e) => e.stopPropagation()}
              className="max-h-[85dvh] max-w-[92vw] rounded-2xl object-contain shadow-2xl"
            />
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}
