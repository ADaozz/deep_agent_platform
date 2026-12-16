"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowUpDown, FolderOpen, Upload, X } from "lucide-react";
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
  type KnowledgeSpace,
  type LibraryFile,
  type ProjectItem,
  knowledgeApi,
  uploadLibraryFile,
} from "@/lib/api";
import { getListViewMemory, setListViewMemory } from "@/lib/navigation";
import { FilePreviewModal } from "./FilePreviewModal";
import { KnowledgePanel } from "./KnowledgePanel";
import { LibraryFileRow } from "./LibraryFileRow";
import { type LibraryFileCategory, classifyLibraryFile } from "./fileTypeMeta";

type LibraryTypeFilter = "all" | LibraryFileCategory;
type LibrarySort = "newest" | "oldest" | "name_asc" | "size_desc";

export interface LibraryHomeViewProps {
  session: AuthSession | null;
  files: LibraryFile[];
  isLoading?: boolean;
  isError?: boolean;
  error?: unknown;
  projects?: ProjectItem[];
  deleting: boolean;
  deleteFailed: boolean;
  onRefresh: () => Promise<unknown> | void;
  onDelete: (file: LibraryFile) => Promise<void> | void;
  onAskInChat: (space: KnowledgeSpace | null) => void;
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
  deleting,
  deleteFailed,
  onRefresh,
  onDelete,
  onAskInChat,
}: LibraryHomeViewProps) {
  const memoryKey = session
    ? `library:${session.tenantId}:${session.principalId}:${session.workspaceId}`
    : "library:anon";
  const initialMemory = useMemo(() => getListViewMemory(memoryKey, "all"), [memoryKey]);

  const [query, setQuery] = useState(initialMemory.query);
  const [typeFilter, setTypeFilter] = useState<LibraryTypeFilter>(
    (initialMemory.filter as LibraryTypeFilter) || "all",
  );
  const [sourceFilter, setSourceFilter] = useState<string>(initialMemory.secondaryFilter ?? "all");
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

  const fileVersion = useMemo(() => files.map((f) => f.file_id).join(":"), [files]);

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
    const list = files.filter((file) => {
      if (typeFilter !== "all" && classifyLibraryFile(file) !== typeFilter) return false;
      if (sourceFilter.startsWith("project:")) {
        const pid = sourceFilter.slice("project:".length);
        if (file.project_id !== pid) return false;
      } else if (sourceFilter !== "all") {
        if ((file.source || "upload").toLowerCase() !== sourceFilter) return false;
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
  }, [files, query, typeFilter, sourceFilter, sortBy]);

  const prevFilterSigRef = useRef(`${query}|${typeFilter}|${sourceFilter}|${sortBy}|${pageSize}`);
  useEffect(() => {
    const sig = `${query}|${typeFilter}|${sourceFilter}|${sortBy}|${pageSize}`;
    if (prevFilterSigRef.current !== sig) {
      prevFilterSigRef.current = sig;
      setPage(1);
    }
  }, [query, typeFilter, sourceFilter, sortBy, pageSize]);

  const totalPages = Math.max(1, Math.ceil(filteredFiles.length / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const pagedFiles = useMemo(
    () => filteredFiles.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredFiles, safePage, pageSize],
  );

  // Only list projects that the user actually has access to and that have files (or available projects)
  const sourceOptions = useMemo(() => {
    const opts = [
      { value: "all", label: "全部来源" },
      { value: "upload", label: "手动上传" },
      { value: "artifact", label: "任务产物" },
      { value: "knowledge", label: "知识库" },
    ];
    for (const p of projects) {
      opts.push({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` });
    }
    return opts;
  }, [projects]);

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
            description="集中管理已上传文件与任务产物，支持多格式在线预览与知识库检索"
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
                    onChange={setSourceFilter}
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

          {session && (
            <KnowledgePanel
              key={[session.tenantId, session.principalId].join(":")}
              version={fileVersion}
              session={session}
              refresh={() => void onRefresh()}
              className="mt-3 mb-0 rounded-none border-0 border-t border-border/50 bg-transparent px-0 pt-3 pb-0"
              onAskInChat={onAskInChat}
            />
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
        {isLoading ? (
          <CollectionLoadingState label="正在加载资料…" />
        ) : isError ? (
          <CollectionErrorState
            title="无法加载资料列表"
            detail={error instanceof Error ? error.message : "请检查网络连接后重试"}
            onRetry={() => void onRefresh()}
          />
        ) : filteredFiles.length === 0 ? (
          <CollectionEmptyState
            icon={<FolderOpen className="size-7" />}
            title={
              query.trim() || typeFilter !== "all" || sourceFilter !== "all"
                ? "未找到匹配的资料"
                : "暂无文件"
            }
            description={
              query.trim() || typeFilter !== "all" || sourceFilter !== "all"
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
                onDelete={(f) => void onDelete(f)}
              />
            ))}
          </CollectionList>
        )}
      </CollectionScrollArea>

      {!isLoading && !isError && filteredFiles.length > 0 && (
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
