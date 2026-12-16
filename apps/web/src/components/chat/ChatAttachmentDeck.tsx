"use client";

import {
  Check,
  ChevronUp,
  Download,
  Eye,
  FileAudio,
  FileCode2,
  FileSpreadsheet,
  FileText,
  FileVideo,
  Image as ImageIcon,
  Layers,
  Loader2,
  Presentation,
  X,
} from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";

import { isImageFile, useAuthorizedMediaUrl } from "@/components/chat/MediaAttachment";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  AUDIO_EXTS,
  classifyLibraryFile,
  fileExtension,
  fileTypeLabel,
  formatFileSize,
} from "@/features/knowledge/fileTypeMeta";
import {
  type ArtifactItem,
  type AuthSession,
  type LibraryFile,
  type MessageAttachment,
  fetchAuthorizedBlob,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const CARD_SIZE = 92;
const COMPACT_CARD_SIZE = 80;
const MIN_CARD_SIZE = 70;
const CARD_GAP = 8;
const COMPACT_CARD_GAP = 6;
const DECK_PAD_X = 12;
const DECK_HEIGHT = 112;
const MAX_STACKED_CARDS = 3;
const MAX_EXPANDED_SLOTS = 6;
const MIN_EXPANDED_SLOTS = 3;
const HOVER_CLOSE_DELAY_MS = 120;

export interface ChatDeckItem {
  id: string;
  fileId?: string;
  artifactId?: string;
  filename: string;
  contentType: string;
  sizeBytes?: number;
  metaLabel?: string;
}

function resolveDownloadEndpoint(item: ChatDeckItem): string | null {
  if (item.fileId) return `/api/v1/files/${encodeURIComponent(item.fileId)}/content`;
  if (item.artifactId) return `/api/v1/artifacts/${encodeURIComponent(item.artifactId)}/download`;
  return null;
}

export function messageAttachmentToDeckItem(att: MessageAttachment): ChatDeckItem {
  return {
    id: att.file_id,
    fileId: att.file_id,
    filename: att.filename,
    contentType: att.content_type || "application/octet-stream",
    sizeBytes: att.size_bytes,
  };
}

export function messageAttachmentToLibraryFile(
  att: MessageAttachment,
  workspaceId: string,
): LibraryFile {
  return {
    file_id: att.file_id,
    workspace_id: workspaceId,
    filename: att.filename,
    content_type: att.content_type || "application/octet-stream",
    size_bytes: att.size_bytes ?? 0,
    source: "upload",
    created_at: "",
  };
}

export function artifactToDeckItem(art: ArtifactItem): ChatDeckItem {
  return {
    id: art.artifact_id,
    artifactId: art.artifact_id,
    filename: art.filename,
    contentType: art.content_type || "application/octet-stream",
    metaLabel: `v${art.latest_version}`,
  };
}

function renderFileTypeBadge(
  filename: string,
  contentType: string,
  size: "sm" | "md" = "sm",
) {
  const cat = classifyLibraryFile({ filename, content_type: contentType });
  const ext = fileExtension(filename);
  const boxCls = size === "md" ? "size-9 rounded-xl" : "size-7 rounded-lg";
  const iconCls = size === "md" ? "size-4" : "size-3.5";

  if (cat === "spreadsheet") {
    return (
      <span className={cn("flex shrink-0 items-center justify-center bg-emerald-500/12 text-emerald-600 dark:bg-emerald-500/18 dark:text-emerald-400", boxCls)}>
        <FileSpreadsheet className={iconCls} />
      </span>
    );
  }
  if (cat === "presentation") {
    return (
      <span className={cn("flex shrink-0 items-center justify-center bg-amber-500/12 text-amber-600 dark:bg-amber-500/18 dark:text-amber-400", boxCls)}>
        <Presentation className={iconCls} />
      </span>
    );
  }
  if (cat === "image") {
    return (
      <span className={cn("flex shrink-0 items-center justify-center bg-sky-500/12 text-sky-600 dark:bg-sky-500/18 dark:text-sky-400", boxCls)}>
        <ImageIcon className={iconCls} />
      </span>
    );
  }
  if (cat === "media") {
    return AUDIO_EXTS.has(ext) ? (
      <span className={cn("flex shrink-0 items-center justify-center bg-indigo-500/12 text-indigo-600 dark:bg-indigo-500/18 dark:text-indigo-400", boxCls)}>
        <FileAudio className={iconCls} />
      </span>
    ) : (
      <span className={cn("flex shrink-0 items-center justify-center bg-pink-500/12 text-pink-600 dark:bg-pink-500/18 dark:text-pink-400", boxCls)}>
        <FileVideo className={iconCls} />
      </span>
    );
  }
  if (cat === "code") {
    return (
      <span className={cn("flex shrink-0 items-center justify-center bg-violet-500/12 text-violet-600 dark:bg-violet-500/18 dark:text-violet-400", boxCls)}>
        <FileCode2 className={iconCls} />
      </span>
    );
  }
  if (ext === "pdf") {
    return (
      <span className={cn("flex shrink-0 items-center justify-center bg-rose-500/12 text-rose-600 dark:bg-rose-500/18 dark:text-rose-400", boxCls)}>
        <FileText className={iconCls} />
      </span>
    );
  }
  return (
    <span className={cn("flex shrink-0 items-center justify-center bg-foreground/[0.06] text-foreground/75 dark:bg-white/[0.09]", boxCls)}>
      <FileText className={iconCls} />
    </span>
  );
}

function formatDeckMeta(item: ChatDeckItem): string {
  const type = fileTypeLabel({ filename: item.filename, content_type: item.contentType });
  if (item.metaLabel) return `${type} · ${item.metaLabel}`;
  if (typeof item.sizeBytes === "number" && item.sizeBytes > 0) {
    return `${type} · ${formatFileSize(item.sizeBytes)}`;
  }
  return type;
}

/**
 * Square card visual content for a single attachment inside the deck.
 * Displays an authorized thumbnail for images when available, or a crisp
 * file-type badge, 2-line truncated filename, and subtle type/size caption.
 */
function DeckCardFace({
  session,
  item,
}: {
  session: AuthSession | null;
  item: ChatDeckItem;
}) {
  const isImage = Boolean(item.fileId) && isImageFile(item.filename, item.contentType);
  const { url: thumbUrl } = useAuthorizedMediaUrl(session, item.fileId ?? "", isImage);
  const meta = formatDeckMeta(item);

  if (isImage && thumbUrl) {
    return (
      <div className="relative flex size-full flex-col overflow-hidden rounded-[15px]">
        <img
          src={thumbUrl}
          alt={item.filename}
          className="h-[54%] w-full shrink-0 object-cover"
        />
        <div className="flex min-h-0 flex-1 flex-col justify-center bg-white/95 px-2 py-1 text-left dark:bg-[#2a2a2d]/95">
          <span className="truncate text-[10.5px] font-medium leading-tight text-foreground">
            {item.filename}
          </span>
          <span className="mt-0.5 truncate text-[9.5px] leading-none text-muted-foreground">
            {meta}
          </span>
        </div>
      </div>
    );
  }

  return (
    <div className="flex size-full flex-col justify-between p-2.5 text-left">
      <div className="flex items-start justify-between gap-1">
        {renderFileTypeBadge(item.filename, item.contentType, "sm")}
      </div>
      <div className="min-w-0">
        <div
          className="line-clamp-2 break-all text-[11px] font-medium leading-[1.24] text-foreground"
          title={item.filename}
        >
          {item.filename}
        </div>
        <div className="mt-1 truncate text-[9.5px] leading-none text-muted-foreground tabular-nums">
          {meta}
        </div>
      </div>
    </div>
  );
}

interface StackedPose {
  x: number;
  y: number;
  rotate: number;
  scale: number;
  opacity: number;
  zIndex: number;
}

function getStackedPose(index: number, count: number, align: "start" | "end"): StackedPose {
  // Subtle fan-out lean away from the anchor edge so folded cards feel light and balanced.
  const dir = align === "end" ? 1 : -1;
  if (index === 0) {
    return { x: 0, y: 8, rotate: 0, scale: 1, opacity: 1, zIndex: 30 };
  }
  if (count === 2) {
    return { x: dir * -8, y: 3, rotate: dir * -6.5, scale: 0.955, opacity: 0.94, zIndex: 20 };
  }
  if (index === 1) {
    return { x: dir * 8, y: 4, rotate: dir * 5.5, scale: 0.96, opacity: 0.95, zIndex: 20 };
  }
  return { x: dir * -10, y: 1, rotate: dir * -8.5, scale: 0.925, opacity: 0.88, zIndex: 10 };
}

export interface ChatAttachmentDeckProps {
  session: AuthSession | null;
  items: ChatDeckItem[];
  align?: "start" | "end";
  onSelectItem: (item: ChatDeckItem) => void;
  onOpenList?: () => void;
  className?: string;
}

/**
 * Lightweight external chat attachment deck inspired by RareUI folder fan-out
 * without any folder shell, flap, or heavy 3D skeuomorphism.
 *
 * - 1 item: single crisp square card (no stacking).
 * - 2–3 items: lightly fanned square stack + `{N} items` badge -> fans out horizontally on hover (desktop) or tap (touch).
 * - 4+ items: at most 3 stacked front cards + `{N} items` badge -> fans out into 3 preview cards + `+N more` card.
 */
export function ChatAttachmentDeck({
  session,
  items,
  align = "end",
  onSelectItem,
  onOpenList,
  className,
}: ChatAttachmentDeckProps) {
  const [expanded, setExpanded] = useState(false);
  const [pinnedByTouch, setPinnedByTouch] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [batchProgress, setBatchProgress] = useState<{ done: number; total: number } | null>(null);
  const [batchDone, setBatchDone] = useState(false);
  const [containerWidth, setContainerWidth] = useState<number>(0);
  const deckRef = useRef<HTMLDivElement>(null);
  const closeTimerRef = useRef<number | undefined>(undefined);
  const batchDoneTimerRef = useRef<number | undefined>(undefined);

  useEffect(() => () => {
    if (batchDoneTimerRef.current !== undefined) window.clearTimeout(batchDoneTimerRef.current);
  }, []);

  useEffect(() => {
    const el = deckRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const next = el.clientWidth;
      if (next > 0) setContainerWidth(next);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const count = items.length;
  const isSingle = count === 1;

  // Adapt expanded slot capacity to available container width (up to 6 slots on desktop,
  // automatically scaling down to 4 or 3 slots on narrow/mobile viewports without clipping).
  const maxExpandedSlots = (() => {
    if (containerWidth <= 0) return MAX_EXPANDED_SLOTS;
    const desktopCapacity = Math.floor((containerWidth + CARD_GAP) / (CARD_SIZE + CARD_GAP));
    if (desktopCapacity >= 4) {
      return Math.min(MAX_EXPANDED_SLOTS, desktopCapacity);
    }
    const compactCapacity = Math.floor(
      (containerWidth + COMPACT_CARD_GAP) / (COMPACT_CARD_SIZE + COMPACT_CARD_GAP),
    );
    return Math.max(MIN_EXPANDED_SLOTS, Math.min(MAX_EXPANDED_SLOTS, compactCapacity));
  })();

  const hasOverflow = count > maxExpandedSlots;
  const expandedVisibleCount = hasOverflow ? maxExpandedSlots - 1 : count;
  const visibleItems = items.slice(0, expandedVisibleCount);
  const stackedVisibleCount = Math.min(visibleItems.length, MAX_STACKED_CARDS);
  const overflowCount = hasOverflow ? count - expandedVisibleCount : 0;
  const slotCount = visibleItems.length + (overflowCount > 0 ? 1 : 0);

  const clearCloseTimer = useCallback(() => {
    if (closeTimerRef.current !== undefined) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = undefined;
    }
  }, []);

  useEffect(() => () => clearCloseTimer(), [clearCloseTimer]);

  // Collapse when tapping outside or pressing Escape while touch/click-expanded.
  useEffect(() => {
    if (!expanded || isSingle) return;
    const onPointerDown = (e: PointerEvent) => {
      if (deckRef.current && !deckRef.current.contains(e.target as Node)) {
        clearCloseTimer();
        setExpanded(false);
        setPinnedByTouch(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        clearCloseTimer();
        setExpanded(false);
        setPinnedByTouch(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [expanded, isSingle, clearCloseTimer]);

  if (count === 0) return null;

  const openList = () => {
    if (onOpenList) {
      onOpenList();
    } else {
      setListOpen(true);
    }
  };

  const downloadableItems = items.filter((item) => Boolean(resolveDownloadEndpoint(item)));
  const canBatchDownload = Boolean(session) && downloadableItems.length > 0;

  const triggerBlobDownload = (blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  };

  const handleDownload = async (item: ChatDeckItem) => {
    const endpoint = resolveDownloadEndpoint(item);
    if (!session || !endpoint || downloadingId || batchProgress) return;
    setDownloadingId(item.id);
    try {
      const { blob } = await fetchAuthorizedBlob(session, endpoint);
      triggerBlobDownload(blob, item.filename);
    } finally {
      setDownloadingId(null);
    }
  };

  const handleBatchDownload = async () => {
    if (!session || !canBatchDownload || batchProgress) return;
    const total = downloadableItems.length;
    setBatchDone(false);
    setBatchProgress({ done: 0, total });
    let downloaded = 0;
    try {
      for (let i = 0; i < downloadableItems.length; i++) {
        const item = downloadableItems[i]!;
        const endpoint = resolveDownloadEndpoint(item);
        if (!endpoint) continue;
        try {
          const { blob } = await fetchAuthorizedBlob(session, endpoint);
          triggerBlobDownload(blob, item.filename);
          downloaded += 1;
        } catch {
          // Continue downloading remaining files even if one fails.
        }
        setBatchProgress({ done: i + 1, total });
        if (i < downloadableItems.length - 1) {
          await new Promise((r) => window.setTimeout(r, 150));
        }
      }
      if (downloaded > 0) {
        setBatchDone(true);
        if (batchDoneTimerRef.current !== undefined) window.clearTimeout(batchDoneTimerRef.current);
        batchDoneTimerRef.current = window.setTimeout(() => setBatchDone(false), 1800);
      }
    } finally {
      setBatchProgress(null);
    }
  };

  // Single attachment: direct square card without stacking or fan-out overhead.
  if (isSingle) {
    const single = items[0]!;
    return (
      <div
        data-testid="chat-attachment-deck"
        data-deck-mode="single"
        data-deck-count="1"
        data-deck-expanded="false"
        className={cn(
          "flex max-w-full",
          align === "end" ? "justify-end" : "justify-start",
          className,
        )}
      >
        <button
          type="button"
          data-testid={`chat-attachment-card-${single.id}`}
          aria-label={`预览附件 ${single.filename}`}
          onClick={(e) => {
            e.stopPropagation();
            onSelectItem(single);
          }}
          style={{ width: CARD_SIZE, height: CARD_SIZE }}
          className={cn(
            "group/card relative cursor-pointer overflow-hidden rounded-2xl border border-black/[0.08] bg-white/95 shadow-[0_2px_8px_-3px_rgba(0,0,0,0.08),0_1px_2px_rgba(0,0,0,0.04)]",
            "transition-[transform,border-color,box-shadow] duration-[200ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
            "hover:-translate-y-0.5 hover:border-black/[0.16] hover:shadow-[0_6px_16px_-6px_rgba(0,0,0,0.14)]",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60",
            "dark:border-white/[0.11] dark:bg-[#2a2a2d]/95 dark:shadow-[0_4px_14px_-4px_rgba(0,0,0,0.5)] dark:hover:border-white/[0.22]",
          )}
        >
          <DeckCardFace session={session} item={single} />
        </button>
      </div>
    );
  }

  const defaultExpandedWidth = slotCount * CARD_SIZE + (slotCount - 1) * CARD_GAP;
  const isCompactFit = containerWidth > 0 && containerWidth < defaultExpandedWidth;
  const activeGap = isCompactFit ? COMPACT_CARD_GAP : CARD_GAP;
  const activeCardSize = isCompactFit
    ? Math.max(
        MIN_CARD_SIZE,
        Math.min(CARD_SIZE, Math.floor((containerWidth - (slotCount - 1) * activeGap) / slotCount)),
      )
    : CARD_SIZE;
  const collapsedCardSize = isCompactFit ? Math.min(CARD_SIZE, Math.max(82, activeCardSize)) : CARD_SIZE;
  const renderCardSize = expanded ? activeCardSize : collapsedCardSize;
  const collapsedWidth = collapsedCardSize + DECK_PAD_X * 2;
  const expandedWidth = slotCount * activeCardSize + (slotCount - 1) * activeGap;
  const deckHeight = Math.max(renderCardSize + 20, DECK_HEIGHT);
  const dirSign = align === "end" ? -1 : 1;

  const handlePointerEnter = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === "touch" || e.pointerType === "pen") return;
    clearCloseTimer();
    setExpanded(true);
  };

  const handlePointerLeave = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === "touch" || e.pointerType === "pen" || pinnedByTouch) return;
    clearCloseTimer();
    closeTimerRef.current = window.setTimeout(() => {
      setExpanded(false);
    }, HOVER_CLOSE_DELAY_MS);
  };

  const handleCardClick = (
    e: React.MouseEvent<HTMLButtonElement>,
    item: ChatDeckItem,
  ) => {
    e.stopPropagation();
    if (!expanded) {
      // Touch / mobile (or click on collapsed deck): first tap expands cleanly instead of accidentally opening card 0.
      clearCloseTimer();
      setExpanded(true);
      setPinnedByTouch(true);
      return;
    }
    onSelectItem(item);
  };

  const handleOverflowClick = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    if (!expanded) {
      clearCloseTimer();
      setExpanded(true);
      setPinnedByTouch(true);
      return;
    }
    openList();
  };

  return (
    <div
      ref={deckRef}
      data-testid="chat-attachment-deck"
      data-deck-mode="stack"
      data-deck-count={String(count)}
      data-deck-expanded={expanded ? "true" : "false"}
      onPointerEnter={handlePointerEnter}
      onPointerLeave={handlePointerLeave}
      className={cn(
        "relative flex w-full max-w-full flex-col",
        align === "end" ? "items-end" : "items-start",
        className,
      )}
    >
      {/* Floating zero-layout-shift action bar above expanded deck (hover bridge via pb-1.5 keeps hover unbroken) */}
      {(canBatchDownload || pinnedByTouch) && (
        <div
          data-testid="chat-attachment-deck-toolbar"
          aria-hidden={!expanded}
          className={cn(
            "absolute bottom-full z-30 flex items-center gap-1.5 pb-1.5 transition-[opacity,transform] duration-[190ms] ease-out motion-reduce:transition-none",
            align === "end" ? "right-0" : "left-0",
            expanded
              ? "pointer-events-auto translate-y-0 opacity-100"
              : "pointer-events-none translate-y-1 opacity-0",
          )}
        >
          {canBatchDownload && (
            <button
              type="button"
              tabIndex={expanded ? 0 : -1}
              data-testid="chat-attachment-deck-batch-download"
              disabled={Boolean(batchProgress)}
              onClick={(e) => {
                e.stopPropagation();
                void handleBatchDownload();
              }}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-white/90 px-2.5 py-0.5 text-[11px] font-medium text-muted-foreground shadow-2xs ring-1 ring-black/[0.06] backdrop-blur-xs transition-colors hover:bg-white hover:text-foreground disabled:cursor-not-allowed disabled:opacity-60 dark:bg-[#2a2a2d]/90 dark:ring-white/[0.09] dark:hover:bg-[#323236]"
            >
              {batchProgress ? (
                <>
                  <Loader2 className="size-3 animate-spin motion-reduce:animate-none" />
                  <span className="tabular-nums">
                    下载中 {batchProgress.done}/{batchProgress.total}
                  </span>
                </>
              ) : batchDone ? (
                <>
                  <Check className="size-3 text-emerald-600 dark:text-emerald-400" />
                  <span>已开始下载</span>
                </>
              ) : (
                <>
                  <Download className="size-3" />
                  <span>批量下载</span>
                </>
              )}
            </button>
          )}
          {pinnedByTouch && (
            <button
              type="button"
              tabIndex={expanded ? 0 : -1}
              data-testid="chat-attachment-deck-collapse"
              onClick={(e) => {
                e.stopPropagation();
                clearCloseTimer();
                setExpanded(false);
                setPinnedByTouch(false);
              }}
              className="inline-flex cursor-pointer items-center gap-0.5 rounded-full bg-white/90 px-2 py-0.5 text-[11px] font-medium text-muted-foreground shadow-2xs ring-1 ring-black/[0.06] backdrop-blur-xs transition-colors hover:bg-white hover:text-foreground dark:bg-[#2a2a2d]/90 dark:ring-white/[0.09] dark:hover:bg-[#323236]"
            >
              <ChevronUp className="size-3" />
              <span>收起</span>
            </button>
          )}
        </div>
      )}

      {/* Scroll-safe wrapper (only scrolls on ultra-narrow viewports below MIN_CARD_SIZE) */}
      <div
        className={cn(
          "max-w-full",
          expanded && containerWidth > 0 && expandedWidth > containerWidth
            ? "overflow-x-auto py-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
            : "overflow-visible",
        )}
      >
        <div
          role="group"
          aria-label={`附件集合，共 ${count} 项`}
          style={{
            width: expanded ? expandedWidth : collapsedWidth,
            height: deckHeight,
          }}
          className="relative shrink-0 transition-[width] duration-[210ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none"
        >
          {visibleItems.map((item, idx) => {
            const inCollapsedStack = idx < MAX_STACKED_CARDS;
            const stacked = inCollapsedStack
              ? getStackedPose(idx, stackedVisibleCount, align)
              : { x: dirSign * -6, y: 6, rotate: 0, scale: 0.88, opacity: 0, zIndex: 8 };
            const targetX = expanded ? dirSign * idx * (activeCardSize + activeGap) : stacked.x;
            const targetY = expanded ? 8 : stacked.y;
            const targetRotate = expanded ? 0 : stacked.rotate;
            const targetScale = expanded ? 1 : stacked.scale;
            const targetOpacity = expanded ? 1 : stacked.opacity;

            return (
              <button
                key={item.id}
                type="button"
                data-testid={`chat-attachment-card-${item.id}`}
                aria-label={expanded ? `预览附件 ${item.filename}` : `展开 ${count} 个附件`}
                tabIndex={expanded || idx === 0 ? 0 : -1}
                aria-hidden={!expanded && !inCollapsedStack}
                onClick={(e) => handleCardClick(e, item)}
                style={{
                  width: renderCardSize,
                  height: renderCardSize,
                  top: 0,
                  ...(align === "end"
                    ? { right: expanded ? 0 : DECK_PAD_X }
                    : { left: expanded ? 0 : DECK_PAD_X }),
                  zIndex: expanded ? 20 + (visibleItems.length - idx) : stacked.zIndex,
                  transform: `translate3d(${targetX}px, ${targetY}px, 0) rotate(${targetRotate}deg) scale(${targetScale})`,
                  opacity: targetOpacity,
                }}
                className={cn(
                  "absolute overflow-hidden rounded-2xl border border-black/[0.08] bg-white/95 shadow-[0_2px_8px_-3px_rgba(0,0,0,0.09),0_1px_2px_rgba(0,0,0,0.04)]",
                  "transition-[transform,opacity,width,height,left,right,border-color,box-shadow] duration-[210ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60",
                  "dark:border-white/[0.11] dark:bg-[#2a2a2d]/95 dark:shadow-[0_4px_14px_-4px_rgba(0,0,0,0.52)]",
                  expanded || inCollapsedStack ? "pointer-events-auto cursor-pointer" : "pointer-events-none",
                  expanded &&
                    "hover:border-black/[0.18] hover:shadow-[0_6px_16px_-6px_rgba(0,0,0,0.16)] dark:hover:border-white/[0.24]",
                )}
              >
                <DeckCardFace session={session} item={item} />
              </button>
            );
          })}

          {overflowCount > 0 && (
            <button
              type="button"
              data-testid="chat-attachment-deck-more"
              aria-label={`查看全部 ${count} 个附件`}
              tabIndex={expanded ? 0 : -1}
              aria-hidden={!expanded}
              onClick={handleOverflowClick}
              style={{
                width: renderCardSize,
                height: renderCardSize,
                top: 0,
                ...(align === "end"
                  ? { right: expanded ? 0 : DECK_PAD_X }
                  : { left: expanded ? 0 : DECK_PAD_X }),
                zIndex: expanded ? 15 : 5,
                transform: expanded
                  ? `translate3d(${dirSign * visibleItems.length * (activeCardSize + activeGap)}px, 8px, 0) rotate(0deg) scale(1)`
                  : `translate3d(${dirSign * -6}px, 6px, 0) rotate(0deg) scale(0.88)`,
                opacity: expanded ? 1 : 0,
              }}
              className={cn(
                "absolute flex flex-col items-center justify-center gap-1 rounded-2xl border border-dashed border-black/[0.14] bg-white/85 px-2 text-center",
                "transition-[transform,opacity,width,height,left,right,border-color,background-color] duration-[210ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
                "dark:border-white/[0.16] dark:bg-[#2a2a2d]/85",
                expanded
                  ? "pointer-events-auto cursor-pointer hover:border-black/[0.24] hover:bg-white dark:hover:border-white/[0.28] dark:hover:bg-[#323236]"
                  : "pointer-events-none",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60",
              )}
            >
              <span className="flex size-7 items-center justify-center rounded-lg bg-foreground/[0.06] text-foreground/75">
                <Layers className="size-3.5" />
              </span>
              <span className="text-xs font-semibold tabular-nums text-foreground">
                +{overflowCount} more
              </span>
              <span className="text-[10px] leading-none text-muted-foreground">
                共 {count} 项
              </span>
            </button>
          )}

          {/* Count badge straddling lower edge of collapsed deck without covering card metadata */}
          <span
            data-testid="chat-attachment-deck-count"
            aria-hidden={expanded}
            className={cn(
              "pointer-events-none absolute bottom-0 z-40 inline-flex items-center rounded-full bg-neutral-900/92 px-2 py-0.5 text-[10px] font-medium leading-tight tabular-nums text-white shadow-xs ring-2 ring-[#ebebeb]",
              "dark:bg-neutral-100/95 dark:text-neutral-900 dark:ring-[#1c1c1e]",
              "transition-[opacity,transform] duration-[190ms] ease-out motion-reduce:transition-none",
              align === "end" ? "right-1" : "left-1",
              expanded ? "scale-95 opacity-0" : "scale-100 opacity-100",
            )}
          >
            {count} items
          </span>
        </div>
      </div>

      {/* Built-in full attachment list dialog when clicking "+N more" */}
      {!onOpenList && (
        <Dialog open={listOpen} onOpenChange={setListOpen}>
          <DialogContent
            showCloseButton={false}
            finalFocus={false}
            data-testid="chat-attachment-list-modal"
            className="flex max-h-[min(76dvh,600px)] w-[min(92vw,480px)] max-w-none flex-col gap-0 overflow-hidden rounded-2xl border border-border/80 bg-background p-0 shadow-2xl sm:max-w-[480px]"
          >
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/70 px-4 py-3">
              <div className="flex items-center gap-2">
                <DialogTitle className="text-sm font-semibold text-foreground">
                  附件列表
                </DialogTitle>
                <span className="rounded-full bg-foreground/[0.06] px-2 py-0.5 text-[11px] font-medium tabular-nums text-muted-foreground">
                  {count} items
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                {canBatchDownload && (
                  <button
                    type="button"
                    data-testid="chat-attachment-list-batch-download"
                    disabled={Boolean(batchProgress)}
                    onClick={() => void handleBatchDownload()}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-foreground/[0.06] px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-foreground/[0.11] disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {batchProgress ? (
                      <>
                        <Loader2 className="size-3.5 animate-spin motion-reduce:animate-none" />
                        <span className="tabular-nums">
                          {batchProgress.done}/{batchProgress.total}
                        </span>
                      </>
                    ) : batchDone ? (
                      <>
                        <Check className="size-3.5 text-emerald-600 dark:text-emerald-400" />
                        <span>已下载</span>
                      </>
                    ) : (
                      <>
                        <Download className="size-3.5" />
                        <span>批量下载</span>
                      </>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  aria-label="关闭附件列表"
                  onClick={() => setListOpen(false)}
                  className="inline-flex size-7 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <X className="size-4" />
                </button>
              </div>
            </div>
            <div className="min-h-0 flex-1 divide-y divide-border/50 overflow-y-auto px-2 py-1.5">
              {items.map((item) => (
                <div
                  key={item.id}
                  data-testid={`chat-attachment-list-item-${item.id}`}
                  className="flex items-center gap-3 rounded-xl px-2.5 py-2.5 transition-colors hover:bg-foreground/[0.04]"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setListOpen(false);
                      onSelectItem(item);
                    }}
                    className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 text-left"
                  >
                    {renderFileTypeBadge(item.filename, item.contentType, "md")}
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium text-foreground" title={item.filename}>
                        {item.filename}
                      </div>
                      <div className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                        {formatDeckMeta(item)}
                      </div>
                    </div>
                  </button>
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      title="预览"
                      aria-label={`预览 ${item.filename}`}
                      onClick={() => {
                        setListOpen(false);
                        onSelectItem(item);
                      }}
                      className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    >
                      <Eye className="size-3.5" />
                    </button>
                    {session && resolveDownloadEndpoint(item) && (
                      <button
                        type="button"
                        title="下载"
                        aria-label={`下载 ${item.filename}`}
                        disabled={downloadingId === item.id || Boolean(batchProgress)}
                        onClick={() => void handleDownload(item)}
                        className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
                      >
                        <Download className="size-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
