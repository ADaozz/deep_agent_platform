"use client";

import { Check, ChevronDown, Code2, History, Loader2, Pencil, X } from "lucide-react";
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import type { WorkflowVersionItem } from "@/lib/api";

const MENU_WIDTH = 296;
const MENU_MAX_HEIGHT = 360;

function formatVersionTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function WorkflowVersionSwitcher({
  versions,
  selectedVersionId,
  publishedVersionId,
  dirty = false,
  isRunning = false,
  disabled = false,
  canRename = true,
  variant = "default",
  onSelectVersion,
  onRenameVersion,
  onOpenVersionApi,
}: {
  versions: WorkflowVersionItem[];
  selectedVersionId: string | null;
  publishedVersionId: string | null;
  dirty?: boolean;
  isRunning?: boolean;
  disabled?: boolean;
  canRename?: boolean;
  variant?: "default" | "icon";
  onSelectVersion: (versionId: string | null) => void;
  onRenameVersion: (versionId: string, name: string) => Promise<void>;
  onOpenVersionApi?: (version: WorkflowVersionItem) => void;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [savingId, setSavingId] = useState<string | null>(null);

  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selectedVersion = selectedVersionId
    ? (versions.find((v) => v.version_id === selectedVersionId) ?? null)
    : null;

  const computePosition = useCallback(() => {
    const anchor = triggerRef.current;
    if (!anchor || typeof window === "undefined") return;
    const rect = anchor.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = rect.right - MENU_WIDTH;
    if (left < 8) left = Math.max(8, rect.left);
    if (left + MENU_WIDTH > vw - 8) left = vw - MENU_WIDTH - 8;
    let top = rect.bottom + 6;
    if (top + MENU_MAX_HEIGHT > vh - 8) {
      top = Math.max(8, rect.top - Math.min(MENU_MAX_HEIGHT, 260) - 6);
    }
    setPos({ top, left });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    computePosition();
  }, [open, computePosition]);

  useEffect(() => {
    if (!editingId) return;
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [editingId]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (menuRef.current?.contains(target) || triggerRef.current?.contains(target)) {
        return;
      }
      setEditingId(null);
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (editingId) {
          e.preventDefault();
          e.stopPropagation();
          setEditingId(null);
          return;
        }
        e.preventDefault();
        setOpen(false);
      }
    };
    const onViewportChange = () => computePosition();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [open, editingId, computePosition]);

  const commitRename = async (ver: WorkflowVersionItem) => {
    const clean = draftName.trim();
    if (clean === (ver.name ?? "").trim()) {
      setEditingId(null);
      return;
    }
    setSavingId(ver.version_id);
    try {
      await onRenameVersion(ver.version_id, clean);
      setEditingId(null);
    } catch {
      // Error feedback is already surfaced by the caller; keep edit open without uncaught rejection.
    } finally {
      setSavingId(null);
    }
  };

  const triggerLabel = selectedVersion
    ? selectedVersion.name?.trim()
      ? `v${selectedVersion.version_num} · ${selectedVersion.name.trim()}`
      : `v${selectedVersion.version_num}`
    : "当前草稿";

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        data-testid="workflow-version-switcher"
        aria-label="切换版本"
        aria-haspopup="menu"
        aria-expanded={open}
        title={
          selectedVersion
            ? `正在查看版本 ${triggerLabel}`
            : isRunning
              ? "当前草稿运行中，可切换查看已发布版本快照"
              : "切换当前草稿或已发布版本"
        }
        onClick={() => {
          if (open) {
            setEditingId(null);
            setOpen(false);
          } else {
            computePosition();
            setOpen(true);
          }
        }}
        className={
          variant === "icon"
            ? `relative inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-[10px] border shadow-2xs transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                selectedVersion
                  ? "border-indigo-500/45 bg-indigo-500/[0.08] text-indigo-600 dark:text-indigo-300"
                  : "border-border/80 bg-muted/45 text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground dark:border-white/[0.1] dark:bg-[#222327] dark:hover:bg-white/[0.07] dark:hover:text-neutral-100"
              }`
            : `inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 text-xs transition-colors enabled:hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50 ${
                selectedVersion
                  ? "border-indigo-500/45 bg-indigo-500/[0.07] text-indigo-700 dark:text-indigo-300"
                  : "border-border text-foreground"
              }`
        }
      >
        {variant === "icon" ? (
          <>
            <History className="size-4 shrink-0" />
            {selectedVersion && (
              <span
                aria-hidden="true"
                className="absolute top-1.5 right-1.5 size-1.5 rounded-full bg-indigo-500"
              />
            )}
          </>
        ) : (
          <>
            <History className="size-3.5 shrink-0 opacity-75" />
            <span className="max-w-[144px] truncate font-medium">{triggerLabel}</span>
            <ChevronDown className={`size-3.5 shrink-0 text-muted-foreground transition-transform duration-150 ${open ? "rotate-180" : ""}`} />
          </>
        )}
      </button>

      {open &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label="版本列表"
            data-testid="workflow-version-menu"
            style={{ top: pos.top, left: pos.left, width: MENU_WIDTH }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[120] overflow-hidden rounded-2xl border border-border/85 bg-popover p-1.5 text-popover-foreground shadow-xl"
          >
            {/* Current Editable Draft */}
            <button
              type="button"
              role="menuitem"
              data-testid="workflow-version-option-draft"
              onClick={() => {
                setEditingId(null);
                setOpen(false);
                onSelectVersion(null);
              }}
              className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors hover:bg-accent hover:text-accent-foreground ${
                selectedVersionId === null ? "bg-accent/70 font-medium text-foreground" : "text-foreground/90"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 rounded-md bg-foreground/[0.07] px-1.5 py-0.5 text-[10.5px] font-medium text-foreground/85">
                  草稿
                </span>
                <span className="truncate">当前草稿</span>
                {isRunning && (
                  <span className="shrink-0 rounded-full border border-border/80 bg-background px-1.5 py-0.25 text-[10px] text-foreground/80">
                    运行中
                  </span>
                )}
                {dirty && (
                  <span className="shrink-0 rounded-full bg-amber-500/15 px-1.5 py-0.25 text-[10px] text-amber-700 dark:text-amber-300">
                    未保存
                  </span>
                )}
              </span>
              {selectedVersionId === null && <Check className="size-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" />}
            </button>

            <div className="my-1.5 flex items-center justify-between border-t border-border/60 px-2.5 pt-1.5 text-[10.5px] font-medium text-muted-foreground">
              <span>已发布版本</span>
              <span className="tabular-nums">{versions.length}</span>
            </div>

            <div className="max-h-[250px] space-y-0.5 overflow-y-auto pr-0.5">
              {versions.length === 0 ? (
                <div className="px-2.5 py-4 text-center text-[11px] text-muted-foreground">
                  暂无已发布版本
                </div>
              ) : (
                versions.map((ver) => {
                  const isSelected = selectedVersionId === ver.version_id;
                  const isPublished = publishedVersionId === ver.version_id;
                  const isEditing = editingId === ver.version_id;
                  const isSaving = savingId === ver.version_id;
                  const displayName = ver.name?.trim() || `版本 v${ver.version_num}`;

                  return (
                    <div
                      key={ver.version_id}
                      data-testid={`workflow-version-option-${ver.version_id}`}
                      className={`group/ver flex items-center gap-1.5 rounded-xl px-2 py-1.5 transition-colors ${
                        isSelected
                          ? "bg-accent/75 text-foreground"
                          : "hover:bg-accent/60 text-foreground/90"
                      }`}
                    >
                      {isEditing ? (
                        <div
                          className="flex min-w-0 flex-1 items-center gap-1"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <span className="shrink-0 rounded-md border border-border/75 bg-background px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums">
                            v{ver.version_num}
                          </span>
                          <input
                            ref={inputRef}
                            type="text"
                            aria-label="编辑版本名称"
                            data-testid={`version-name-input-${ver.version_id}`}
                            value={draftName}
                            disabled={isSaving}
                            placeholder={`版本 v${ver.version_num}`}
                            maxLength={120}
                            onChange={(e) => setDraftName(e.target.value)}
                            onKeyDown={(e) => {
                              e.stopPropagation();
                              if (e.key === "Enter") {
                                e.preventDefault();
                                void commitRename(ver);
                              } else if (e.key === "Escape") {
                                e.preventDefault();
                                setEditingId(null);
                              }
                            }}
                            className="h-7 min-w-0 flex-1 rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus:border-foreground/45"
                          />
                          <button
                            type="button"
                            aria-label="保存版本名称"
                            data-testid={`save-version-name-${ver.version_id}`}
                            disabled={isSaving}
                            onClick={() => void commitRename(ver)}
                            className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md bg-foreground text-background hover:opacity-90 disabled:opacity-45"
                          >
                            {isSaving ? <Loader2 className="size-3 animate-spin" /> : <Check className="size-3" />}
                          </button>
                          <button
                            type="button"
                            aria-label="取消编辑版本名称"
                            disabled={isSaving}
                            onClick={() => setEditingId(null)}
                            className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                          >
                            <X className="size-3" />
                          </button>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setEditingId(null);
                              setOpen(false);
                              onSelectVersion(ver.version_id);
                            }}
                            className="flex min-w-0 flex-1 cursor-pointer items-start gap-2 text-left"
                          >
                            <span className="mt-0.5 shrink-0 rounded-md border border-border/75 bg-background/80 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-foreground/85">
                              v{ver.version_num}
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center gap-1.5">
                                <span className="truncate text-xs font-medium text-foreground">
                                  {displayName}
                                </span>
                                {isPublished && (
                                  <span className="shrink-0 rounded-md bg-emerald-500/12 px-1.5 py-0.25 text-[9.5px] font-medium text-emerald-700 dark:text-emerald-300">
                                    线上
                                  </span>
                                )}
                              </span>
                              <span className="mt-0.5 block truncate text-[10.5px] tabular-nums text-muted-foreground">
                                <span className="font-mono">#{ver.short_hash || ver.dsl_hash.slice(0, 8)}</span>
                                {" · "}
                                {formatVersionTime(ver.created_at)}
                                {Array.isArray(ver.dsl?.nodes) ? ` · ${ver.dsl.nodes.length} 节点` : ""}
                              </span>
                            </span>
                          </button>

                          <div className="flex shrink-0 items-center gap-0.5">
                            {onOpenVersionApi && (
                              <button
                                type="button"
                                aria-label={`查看版本 v${ver.version_num} API 接口`}
                                data-testid={`version-api-btn-${ver.version_id}`}
                                title="查看固定版本 API 接口与密钥"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setEditingId(null);
                                  setOpen(false);
                                  onOpenVersionApi(ver);
                                }}
                                className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground opacity-70 transition-opacity hover:bg-muted hover:text-foreground group-hover/ver:opacity-100"
                              >
                                <Code2 className="size-3" />
                              </button>
                            )}
                            {canRename && (
                              <button
                                type="button"
                                aria-label={`编辑版本 v${ver.version_num} 名称`}
                                data-testid={`rename-version-btn-${ver.version_id}`}
                                title="编辑版本名称"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setDraftName(ver.name ?? "");
                                  setEditingId(ver.version_id);
                                }}
                                className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground opacity-65 transition-opacity hover:bg-muted hover:text-foreground group-hover/ver:opacity-100"
                              >
                                <Pencil className="size-3" />
                              </button>
                            )}
                            {isSelected && (
                              <Check className="size-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" />
                            )}
                          </div>
                        </>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
