"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowUpDown, FolderOpen, MessageSquare, Upload, X } from "lucide-react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  COLLECTION_PRIMARY_CTA_CLASS,
  CollectionEmptyState,
  CollectionErrorState,
  CollectionList,
  CollectionLoadingState,
  CollectionPageHeader,
  CollectionToolbar,
} from "@/components/ui/collection-list";
import { CollectionScrollArea } from "@/components/ui/collection-scroll-area";
import { ListPagination } from "@/components/ui/list-pagination";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type IndexedDocument,
  type LibraryFile,
  type ProjectItem,
  fetchLibraryFiles,
  knowledgeApi,
  uploadLibraryFile,
} from "@/lib/api";
import { getListViewMemory, setListViewMemory } from "@/lib/navigation";
import { FilePreviewModal } from "./FilePreviewModal";
import { LibraryFileRow } from "./LibraryFileRow";
import { type LibraryFileCategory, classifyLibraryFile } from "./fileTypeMeta";

type LibraryTypeFilter = "all" | LibraryFileCategory;
type LibraryScopeFilter = "all" | "participated" | "uploaded";
type LibrarySort = "newest" | "oldest" | "name_asc" | "size_desc";

export interface LibraryHomeViewProps {
  session: AuthSession | null;
  files: LibraryFile[];
  isLoading?: boolean;
  isError?: boolean;
  error?: unknown;
  projects?: ProjectItem[];
  conversationFilter?: { conversationId: string; title?: string } | null;
  onClearConversationFilter?: () => void;
  deleting: boolean;
  deleteFailed: boolean;
  onRefresh: () => Promise<unknown> | void;
  onDelete: (file: LibraryFile) => Promise<void> | void;
  onAddToConversation?: (file: LibraryFile) => void;
  onAddToGroup?: (file: LibraryFile) => void;
}

/**
 * Dedicated Library resource page extracted from WorkspaceApp, unified visually
 * with GroupsHomeView and WorkflowsHomeView (header benchmark, search/filter/sort
 * toolbar, Flat Resource List, pagination, and centered Lightbox file preview).
 */
export function LibraryHomeView({
  session,
  files,
  isLoading = false,
  isError = false,
  error,
  projects = [],
  conversationFilter = null,
  onClearConversationFilter,
  deleting,
  deleteFailed,
  onRefresh,
  onDelete,
  onAddToConversation,
  onAddToGroup,
}: LibraryHomeViewProps) {
  const memoryKey = session
    ? `library:${session.tenantId}:${session.principalId}:${session.workspaceId}`
    : "library:anon";
  const initialMemory = useMemo(() => getListViewMemory(memoryKey, "all"), [memoryKey]);

  const [query, setQuery] = useState(initialMemory.query);
  const [typeFilter, setTypeFilter] = useState<LibraryTypeFilter>(
    (initialMemory.filter as LibraryTypeFilter) || "all",
  );
  const [sourceFilter, setSourceFilter] = useState<LibraryScopeFilter>(
    initialMemory.secondaryFilter === "participated" || initialMemory.secondaryFilter === "uploaded"
      ? initialMemory.secondaryFilter
      : "all",
  );
  const [sortBy, setSortBy] = useState<LibrarySort>(
    initialMemory.sort === "oldest" ||
      initialMemory.sort === "name_asc" ||
      initialMemory.sort === "size_desc"
      ? initialMemory.sort
      : "newest",
  );
  const [page, setPage] = useState(initialMemory.page ?? 1);
  const [pageSize, setPageSize] = useState(20);
  const [uploadFailures, setUploadFailures] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [previewFile, setPreviewFile] = useState<LibraryFile | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const restoredScrollRef = useRef(false);

  const {
    data: conversationFiles,
    isLoading: convFilesLoading,
    isError: convFilesIsError,
    error: convFilesError,
    refetch: refetchConvFiles,
  } = useQuery<LibraryFile[]>({
    queryKey: [
      "library-conversation-files",
      session?.tenantId,
      session?.principalId,
      session?.workspaceId,
      conversationFilter?.conversationId ?? "",
    ],
    enabled: Boolean(session && conversationFilter?.conversationId),
    queryFn: () => fetchLibraryFiles(session!, "", 500, conversationFilter!.conversationId),
    staleTime: 10_000,
  });

  const activeFiles = conversationFilter ? (conversationFiles ?? []) : files;
  const effectiveLoading = conversationFilter ? convFilesLoading : isLoading;
  const effectiveError = conversationFilter ? convFilesIsError : isError;
  const effectiveErrorObj = conversationFilter ? convFilesError : error;

  const fileVersion = useMemo(() => activeFiles.map((f) => f.file_id).join(":"), [activeFiles]);

  // Fetch base index status to surface real parse/indexing status on file rows
  const { data: baseDocs = [] } = useQuery<IndexedDocument[]>({
    queryKey: ["knowledge", session?.tenantId, session?.principalId, "base", fileVersion],
    enabled: Boolean(session),
    queryFn: () => knowledgeApi(session!).documents("base"),
    staleTime: 10_000,
  });

  const indexMap = useMemo(() => {
    const map = new Map<string, IndexedDocument>();
    for (const d of baseDocs) map.set(d.file_id, d);
    return map;
  }, [baseDocs]);

  const projectMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const p of projects) map.set(p.project_id, p.name);
    return map;
  }, [projects]);

  useLayoutEffect(() => {
    if (restoredScrollRef.current || isLoading) return;
    restoredScrollRef.current = true;
    const el = scrollRef.current;
    if (el && initialMemory.scrollTop > 0) {
      el.scrollTop = initialMemory.scrollTop;
    }
  }, [isLoading, initialMemory.scrollTop]);

  useEffect(() => {
    setListViewMemory(memoryKey, {
      query,
      filter: typeFilter,
      secondaryFilter: sourceFilter,
      sort: sortBy,
      page,
      scrollTop: scrollRef.current?.scrollTop ?? initialMemory.scrollTop,
    });
  }, [memoryKey, query, typeFilter, sourceFilter, sortBy, page, initialMemory.scrollTop]);

  const filteredFiles = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = activeFiles.filter((file) => {
      if (typeFilter !== "all" && classifyLibraryFile(file) !== typeFilter) return false;
      if (sourceFilter === "participated") {
        if (!file.participated) return false;
      } else if (sourceFilter === "uploaded") {
        const isMyUpload = file.owner_principal_id
          ? file.owner_principal_id === session?.principalId
          : (file.source || "upload").toLowerCase() === "upload";
        if (!isMyUpload) return false;
      }
      if (!q) return true;
      return file.filename.toLowerCase().includes(q);
    });

    return [...list].sort((a, b) => {
      if (sortBy === "oldest") {
        return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
      }
      if (sortBy === "name_asc") {
        return a.filename.localeCompare(b.filename, "zh-CN");
      }
      if (sortBy === "size_desc") {
        return (b.size_bytes ?? 0) - (a.size_bytes ?? 0);
      }
      return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
    });
  }, [activeFiles, query, typeFilter, sourceFilter, sortBy, session?.principalId]);

  const prevFilterSigRef = useRef(
    `${query}|${typeFilter}|${sourceFilter}|${sortBy}|${pageSize}|${conversationFilter?.conversationId ?? ""}`,
  );
  useEffect(() => {
    const sig = `${query}|${typeFilter}|${sourceFilter}|${sortBy}|${pageSize}|${conversationFilter?.conversationId ?? ""}`;
    if (prevFilterSigRef.current !== sig) {
      prevFilterSigRef.current = sig;
      setPage(1);
    }
  }, [query, typeFilter, sourceFilter, sortBy, pageSize, conversationFilter?.conversationId]);

  const totalPages = Math.max(1, Math.ceil(filteredFiles.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const pagedFiles = useMemo(
    () => filteredFiles.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredFiles, safePage, pageSize],
  );

  const sourceOptions = useMemo(
    () => [
      { value: "all", label: "全部" },
      { value: "participated", label: "我参与的" },
      { value: "uploaded", label: "我上传的" },
    ],
    [],
  );

  const handleUploadChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files?.length || !session) return;
    const picked = Array.from(e.target.files);
    e.target.value = "";
    setUploadFailures(0);
    setUploading(true);
    void Promise.allSettled(picked.map((f) => uploadLibraryFile(session, f))).then((results) => {
      setUploadFailures(results.filter((r) => r.status === "rejected").length);
      setUploading(false);
      return onRefresh();
    });
  };

  return (
    <section
      data-testid="library-view"
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      <div className="shrink-0 px-4 pt-6 sm:px-8 sm:pt-9">
        <div className="mx-auto flex w-full max-w-[900px] flex-col">
          <CollectionPageHeader
            title="资料"
            description="集中管理已上传文件，支持多格式在线预览与知识库检索"
            action={
              <label
                data-testid="library-upload-btn"
                className={COLLECTION_PRIMARY_CTA_CLASS}
              >
                <Upload className="size-4" />
                <span>{uploading ? "上传中…" : "上传文件"}</span>
                <input
                  type="file"
                  multiple
                  disabled={uploading || !session}
                  className="hidden"
                  onChange={handleUploadChange}
                />
              </label>
            }
          />

          <CollectionToolbar
            searchValue={query}
            onSearchChange={setQuery}
            searchPlaceholder="搜索文件名…"
            searchAriaLabel="搜索资料"
            searchTestId="library-search-input"
            filters={
              <>
                <div className="w-32 shrink-0 sm:w-36" data-testid="library-type-filter">
                  <SelectMenu
                    variant="pill"
                    ariaLabel="按文件类型筛选"
                    value={typeFilter}
                    onChange={(v) => setTypeFilter(v as LibraryTypeFilter)}
                    options={[
                      { value: "all", label: "全部类型" },
                      { value: "document", label: "文档" },
                      { value: "spreadsheet", label: "表格" },
                      { value: "presentation", label: "演示" },
                      { value: "image", label: "图片" },
                      { value: "media", label: "音视频" },
                      { value: "code", label: "代码与文本" },
                    ]}
                    className="w-full"
                  />
                </div>
                <div className="w-36 shrink-0 sm:w-40" data-testid="library-source-filter">
                  <SelectMenu
                    variant="pill"
                    ariaLabel="按来源或项目筛选资料"
                    value={sourceFilter}
                    onChange={(v) => setSourceFilter(v as LibraryScopeFilter)}
                    options={sourceOptions}
                    className="w-full"
                  />
                </div>
              </>
            }
            sortControl={
              <div className="w-32 shrink-0" data-testid="library-sort-select">
                <SelectMenu
                  variant="pill"
                  ariaLabel="排序资料"
                  value={sortBy}
                  onChange={(v) => setSortBy(v as LibrarySort)}
                  options={[
                    { value: "newest", label: "最新上传", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "oldest", label: "最早上传", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "name_asc", label: "名称 A–Z", icon: <ArrowUpDown className="size-3.5" /> },
                    { value: "size_desc", label: "文件大小", icon: <ArrowUpDown className="size-3.5" /> },
                  ]}
                  className="w-full"
                />
              </div>
            }
          />

          {conversationFilter && (
            <div
              data-testid="library-conversation-filter-bar"
              className="mt-3 flex items-center justify-between gap-2 rounded-xl border border-border/70 bg-background/70 px-3 py-2 text-xs text-foreground"
            >
              <div className="flex min-w-0 items-center gap-2">
                <MessageSquare className="size-3.5 shrink-0 text-muted-foreground" />
                <span className="truncate">
                  会话文档：{conversationFilter.title || conversationFilter.conversationId}
                </span>
              </div>
              {onClearConversationFilter && (
                <button
                  type="button"
                  onClick={onClearConversationFilter}
                  className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg px-2 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <X className="size-3" />
                  <span>查看全部</span>
                </button>
              )}
            </div>
          )}

          {(uploadFailures > 0 || deleteFailed) && (
            <div
              role="alert"
              className="mt-3 flex items-center justify-between gap-2 rounded-xl border border-rose-500/25 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-700 dark:text-rose-300"
            >
              <span>
                {uploadFailures > 0
                  ? `${uploadFailures} 个文件上传失败，请重试。`
                  : "文件删除失败，请重试。"}
              </span>
              {uploadFailures > 0 && (
                <button type="button" onClick={() => setUploadFailures(0)} aria-label="关闭提示">
                  <X className="size-3.5" />
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Scrollable Flat Resource List with Top Scroll-Edge Fade */}
      <CollectionScrollArea
        scrollRef={scrollRef}
        maskTestId="library-scroll-fade-mask"
        scrollTestId="library-scroll-container"
        ariaLabel="资料文件列表"
        viewportClassName="px-4 sm:px-8"
        onScroll={(e) => {
          setListViewMemory(memoryKey, {
            query,
            filter: typeFilter,
            secondaryFilter: sourceFilter,
            sort: sortBy,
            page: safePage,
            scrollTop: e.currentTarget.scrollTop,
          });
        }}
      >
        {effectiveLoading ? (
          <CollectionLoadingState label="正在加载资料…" />
        ) : effectiveError ? (
          <CollectionErrorState
            title="无法加载资料列表"
            detail={effectiveErrorObj instanceof Error ? effectiveErrorObj.message : "请检查网络连接后重试"}
            onRetry={() => {
              if (conversationFilter) void refetchConvFiles();
              else void onRefresh();
            }}
          />
        ) : filteredFiles.length === 0 ? (
          <CollectionEmptyState
            icon={<FolderOpen className="size-7" />}
            title={
              conversationFilter
                ? "该会话暂无关联文档"
                : query.trim() || typeFilter !== "all" || sourceFilter !== "all"
                  ? "未找到匹配的资料"
                  : "暂无文件"
            }
            description={
              conversationFilter
                ? "此会话中还没有附加过文档。"
                : query.trim() || typeFilter !== "all" || sourceFilter !== "all"
                  ? "换个关键词试试，或清空筛选条件。"
                  : "上传文档、表格、图片或音视频文件，支持在线预览与知识库检索。"
            }
          />
        ) : (
          <CollectionList testId="library-flat-list">
            {pagedFiles.map((file) => (
              <LibraryFileRow
                key={file.file_id}
                session={session}
                file={file}
                projectName={file.project_id ? (projectMap.get(file.project_id) ?? null) : null}
                indexStatus={indexMap.get(file.file_id) ?? null}
                active={previewFile?.file_id === file.file_id}
                deleting={deleting}
                onPreviewDocument={(f) => setPreviewFile(f)}
                onAddToConversation={onAddToConversation}
                onAddToGroup={onAddToGroup}
                onDelete={(f) => void onDelete(f)}
              />
            ))}
          </CollectionList>
        )}
      </CollectionScrollArea>

      {!effectiveLoading && !effectiveError && filteredFiles.length > 0 && (
        <div className="shrink-0 px-4 pt-3 pb-4 sm:px-8 sm:pb-6">
          <div className="mx-auto w-full max-w-[900px]">
            <ListPagination
              className="mt-0"
              totalItems={filteredFiles.length}
              page={safePage}
              pageSize={pageSize}
              onPageChange={(nextPage) => {
                setPage(nextPage);
                scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
              }}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
                scrollRef.current?.scrollTo({ top: 0 });
              }}
              testId="library-pagination"
            />
          </div>
        </div>
      )}

      {/* Centered Large Lightbox Preview Modal (never uses right-side citation drawer) */}
      <FilePreviewModal
        session={session}
        file={previewFile}
        onClose={() => setPreviewFile(null)}
      />
    </section>
  );
}
