"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { cn } from "cn";
import { BookOpen, FolderOpen, MessageSquare, X } from "lucide-react";
import { useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, type KnowledgeSpace, knowledgeApi } from "@/lib/api";

const KNOWLEDGE_UPLOAD_ACCEPT = [
  ".docx",
  ".xlsx",
  ".xlsm",
  ".pptx",
  ".pdf",
  ".md",
  ".markdown",
  ".txt",
  ".rst",
  ".csv",
  ".tsv",
  ".json",
  ".jsonl",
  ".ndjson",
  ".html",
  ".htm",
  ".xhtml",
  ".xml",
  ".yaml",
  ".yml",
  ".toml",
  ".ini",
  ".cfg",
  ".conf",
  ".log",
  ".sql",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".bmp",
  ".tif",
  ".tiff",
  ".gif",
  ".svg",
].join(",");

export function KnowledgePanel({
  session,
  refresh,
  version,
  initialSpace = "base",
  onAskInChat,
  className,
}: {
  version: string;
  initialSpace?: string;
  session: AuthSession;
  refresh: () => void;
  onAskInChat?: (space: KnowledgeSpace | null) => void;
  className?: string;
}) {
  const api = knowledgeApi(session);
  const modal = useModalHost();
  const scope = ["knowledge", session.tenantId, session.principalId];
  const [space, setSpace] = useState(initialSpace);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const spaces = useQuery({ queryKey: scope, queryFn: api.spaces });
  const documents = useQuery({
    queryKey: [...scope, space, version],
    queryFn: () => api.documents(space),
    refetchInterval: (query) =>
      query.state.data?.some(
        (d) => !d.indexed && (d.state === "parsing" || (d.state === "pending" && query.state.dataUpdateCount < 4)),
      )
        ? 2000
        : false,
  });
  const busy = useMutation({
    mutationFn: async (action: () => Promise<void>) => {
      await action();
    },
    onSettled: () => {
      void spaces.refetch();
      void documents.refetch();
    },
  });
  const pending = busy.isPending;
  const activeSpaceObj = spaces.data?.find((s) => s.space_id === space) ?? null;
  const unindexedDocs =
    documents.data?.filter((d) => !d.indexed && d.state !== "pending" && d.state !== "ready") ?? [];

  return (
    <div className={cn("mb-5 space-y-3 rounded-2xl border border-border/70 bg-background/70 p-3 text-sm", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <SelectMenu
            ariaLabel="检索范围"
            value={space}
            disabled={pending}
            onChange={(nextSpace) => {
              setSpace(nextSpace);
              busy.reset();
            }}
            options={[
              { value: "base", label: "默认资料库（自动检索）", icon: <FolderOpen className="size-3.5" /> },
              ...(spaces.data ?? []).map((s) => ({
                value: s.space_id,
                label: s.name,
                icon: <BookOpen className="size-3.5" />,
              })),
            ]}
          />
          <Button size="sm" variant="ghost" disabled={pending} onClick={() => setCreating(!creating)}>
            {creating ? "取消" : "新建资料集"}
          </Button>
          {space !== "base" && (
            <>
              <Button
                size="sm"
                variant="ghost"
                disabled={pending}
                onClick={() =>
                  busy.mutate(async () => {
                    const files = await modal.open(LibraryPickerModal, { session });
                    for (const file of files ?? []) await api.include(space, file.file_id);
                  })
                }
              >
                从已有资料添加
              </Button>
              <label className="cursor-pointer rounded-lg px-2 py-1 text-xs font-medium hover:bg-muted">
                上传到此资料集
                <input
                  type="file"
                  className="sr-only"
                  disabled={pending}
                  accept={KNOWLEDGE_UPLOAD_ACCEPT}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (file)
                      busy.mutate(async () => {
                        await api.upload(space, file);
                        refresh();
                      });
                  }}
                />
              </label>
            </>
          )}
        </div>
        {onAskInChat && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => onAskInChat(space === "base" ? null : activeSpaceObj)}
            className="gap-1.5 text-xs"
          >
            <MessageSquare className="size-3.5" />
            {space === "base" ? "去对话中提问" : "基于此资料集提问"}
          </Button>
        )}
      </div>

      {creating && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            busy.mutate(async () => {
              const created = await api.create(name.trim());
              setSpace(created.space_id);
              setCreating(false);
              setName("");
            });
          }}
        >
          <Input
            aria-label="资料集名称"
            placeholder="输入专题资料集名称"
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={pending || !name.trim()}>
            创建
          </Button>
        </form>
      )}

      {space !== "base" && documents.data && (
        <div className="flex max-h-32 flex-wrap gap-1 overflow-auto text-xs text-muted-foreground">
          {!documents.data.length && "尚未添加资料"}
          {documents.data.map((file) => (
            <span key={file.file_id} className="flex max-w-full items-center gap-1 rounded-lg bg-muted px-2">
              <span className="truncate">{file.filename}</span>
              <Button
                type="button"
                size="icon"
                className="size-7"
                variant="ghost"
                disabled={pending}
                aria-label={"从资料集移除 " + file.filename}
                onClick={() => busy.mutate(() => api.remove(space, file.file_id))}
              >
                <X />
              </Button>
            </span>
          ))}
        </div>
      )}

      {unindexedDocs.length > 0 && (
        <div className="dap-subtle-scroll max-h-24 space-y-1.5 overflow-y-auto">
          {unindexedDocs.map((d) => (
            <div key={d.file_id} className="flex items-center gap-2 text-xs text-muted-foreground">
              <span className="truncate">{d.filename}</span>
              {d.state === "parsing" ? (
                <span className="shrink-0">正在解析...</span>
              ) : d.state === "unsupported" ? (
                <span className="shrink-0">暂不支持此格式</span>
              ) : (
                <>
                  <span className="shrink-0">{d.state === "interrupted" ? "处理已中断" : "解析失败"}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={pending}
                    onClick={() =>
                      busy.mutate(async () => {
                        await api.retry(space, d.file_id);
                      })
                    }
                  >
                    重试
                  </Button>
                </>
              )}
            </div>
          ))}
        </div>
      )}

      {(busy.isError || spaces.isError || documents.isError) && (
        <p role="alert" className="text-destructive">
          操作失败，请检查资料权限或重试。
        </p>
      )}
    </div>
  );
}
