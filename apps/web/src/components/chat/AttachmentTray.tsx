"use client";

/**
 * ChatGPT-style compact Attachment Tray & `+` Upload/Library menu.
 * Shows ONLY: Icon/Thumbnail, Filename, File Type badge, Upload Status, Retry/Remove.
 * Never shows internal storage paths, file UUIDs, chunk counts, or parse logs.
 */

import {
  Attachment,
  AttachmentAction,
  AttachmentActions,
  AttachmentContent,
  AttachmentDescription,
  AttachmentGroup,
  AttachmentMedia,
  AttachmentTitle,
} from "@/components/ui/attachment";
import { Switch } from "@/components/ui/switch";
import { AlertCircle, BookOpen, Brain, FileSpreadsheet, FileText, FolderOpen, Image as ImageIcon, Loader2, Paperclip, Plus, RotateCcw, ShieldCheck, Upload, X } from "lucide-react";
import React, { useRef, useState } from "react";

import type { ComposerAttachment } from "@/lib/store";

function fileExtensionLabel(filename: string, contentType: string): string {
  const dot = filename.lastIndexOf(".");
  if (dot > 0 && dot < filename.length - 1) {
    return filename.slice(dot + 1).toUpperCase().slice(0, 6);
  }
  if (contentType.startsWith("image/")) return "IMG";
  return "FILE";
}

function FileTypeIcon({ filename, contentType }: { filename: string; contentType: string }) {
  const lower = filename.toLowerCase();
  if (contentType.startsWith("image/")) return <ImageIcon className="size-4 text-sky-600" />;
  if (lower.endsWith(".xlsx") || lower.endsWith(".xls") || lower.endsWith(".csv")) {
    return <FileSpreadsheet className="size-4 text-emerald-600" />;
  }
  if (lower.endsWith(".pdf") || lower.endsWith(".docx") || lower.endsWith(".pptx") || lower.endsWith(".md")) {
    return <FileText className="size-4 text-indigo-600" />;
  }
  return <Paperclip className="size-4 text-neutral-500" />;
}

export function AttachmentTray({
  attachments,
  onRemove,
  onRetry,
}: {
  attachments: ComposerAttachment[];
  onRemove: (localId: string) => void;
  onRetry: (att: ComposerAttachment) => void;
}) {
  if (!attachments.length) return null;

  return (
    <AttachmentGroup className="mb-2 max-h-[25dvh] flex-wrap overflow-y-auto p-1" data-testid="attachment-tray">
      {attachments.map((att) => {
        const ext = fileExtensionLabel(att.filename, att.contentType);
        return (
          <Attachment
            key={att.localId}
            state={att.status === "uploading" ? "uploading" : att.status === "error" ? "error" : "done"}
            size="xs"
            className="max-w-[240px]"
          >
            <AttachmentMedia variant={att.previewUrl ? "image" : "icon"}>
              {att.previewUrl ? (
                <img src={att.previewUrl} alt={att.filename} />
              ) : (
                <FileTypeIcon filename={att.filename} contentType={att.contentType} />
              )}
            </AttachmentMedia>
            <AttachmentContent>
              <AttachmentTitle title={att.filename}>{att.filename}</AttachmentTitle>
              <AttachmentDescription>
                <span>{ext}</span>
                {att.status === "uploading" && (
                  <span className="ml-1.5 inline-flex items-center gap-1">
                    <Loader2 className="size-3 animate-spin" /> 上传中
                  </span>
                )}
                {att.status === "error" && (
                  <span className="ml-1.5 inline-flex items-center gap-1">
                    <AlertCircle className="size-3" /> 失败
                  </span>
                )}
              </AttachmentDescription>
            </AttachmentContent>
            <AttachmentActions>
              {att.status === "error" && (
                <AttachmentAction aria-label={`重试上传 ${att.filename}`} onClick={() => onRetry(att)}>
                  <RotateCcw />
                </AttachmentAction>
              )}
              <AttachmentAction aria-label={`${att.status === "uploading" ? "取消上传" : "移除"} ${att.filename}`} onClick={() => onRemove(att.localId)}>
                <X />
              </AttachmentAction>
            </AttachmentActions>
          </Attachment>
        );
      })}
    </AttachmentGroup>
  );
}

export function AttachmentMenuButton({
  onSelectLocalFiles,
  onOpenLibrary,
  onOpenKnowledge,
  globalMemoryEnabled,
  onToggleGlobalMemory,
  permissionMode,
  onTogglePermissionMode,
  disabled = false,
}: {
  onSelectLocalFiles: (files: FileList | File[]) => void;
  onOpenLibrary: () => void;
  onOpenKnowledge?: () => void;
  globalMemoryEnabled?: boolean;
  onToggleGlobalMemory?: (next: boolean) => void;
  permissionMode?: "ask" | "allow";
  onTogglePermissionMode?: (next: "ask" | "allow") => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <div className="relative" onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}
      onKeyDown={event => { if (event.key === "Escape") { setOpen(false); event.currentTarget.querySelector("button")?.focus(); } }}>
      <input
        ref={inputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) {
            onSelectLocalFiles(e.target.files);
            e.target.value = "";
          }
          setOpen(false);
        }}
      />
      <button
        type="button"
        aria-label="添加附件"
        aria-expanded={open}
        aria-haspopup="menu"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className="flex size-8 items-center justify-center rounded-full border border-neutral-200 bg-white text-neutral-600 transition-colors hover:bg-neutral-100 hover:text-neutral-900 disabled:opacity-40 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-300 dark:hover:bg-neutral-800"
      >
        <Plus className="size-4" />
      </button>
      {open && (
        <div
          role="menu"
          className="absolute bottom-10 left-0 z-30 w-52 rounded-xl border border-neutral-200 bg-white p-1.5 shadow-lg dark:border-neutral-800 dark:bg-neutral-900"
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => inputRef.current?.click()}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-neutral-800 hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-neutral-800"
          >
            <Upload className="size-3.5" /> 上传本地文件
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onOpenLibrary();
            }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-neutral-800 hover:bg-neutral-100 dark:text-neutral-100 dark:hover:bg-neutral-800"
          >
            <FolderOpen className="size-3.5" /> 从文件库选择
          </button>
          {onOpenKnowledge && <button type="button" role="menuitem"
            onClick={() => { setOpen(false); onOpenKnowledge(); }}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-medium hover:bg-muted">
            <BookOpen className="size-3.5" /> 限定知识来源
          </button>}
          {(onToggleGlobalMemory || onTogglePermissionMode) && (
            <div className="my-1 border-t border-border/70" />
          )}
          {onToggleGlobalMemory && typeof globalMemoryEnabled === "boolean" && (
            <div
              role="menuitemcheckbox"
              aria-checked={globalMemoryEnabled}
              className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-neutral-800 hover:bg-muted dark:text-neutral-100"
            >
              <span className="inline-flex items-center gap-2">
                <Brain className="size-3.5 text-muted-foreground" />
                <span>长期记忆</span>
              </span>
              <Switch
                aria-label="长期记忆开关"
                checked={globalMemoryEnabled}
                onCheckedChange={(checked) => onToggleGlobalMemory(Boolean(checked))}
              />
            </div>
          )}
          {onTogglePermissionMode && permissionMode && (
            <div
              role="menuitemcheckbox"
              aria-checked={permissionMode === "ask"}
              className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-neutral-800 hover:bg-muted dark:text-neutral-100"
            >
              <span className="inline-flex items-center gap-2">
                <ShieldCheck className="size-3.5 text-muted-foreground" />
                <span>执行前审批</span>
              </span>
              <Switch
                aria-label="执行前审批开关"
                checked={permissionMode === "ask"}
                onCheckedChange={(checked) => onTogglePermissionMode(checked ? "ask" : "allow")}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
