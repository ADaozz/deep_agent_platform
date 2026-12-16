"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, BookOpen, FileText, FolderKanban, Plus, Settings2, Trash2, Users, X } from "lucide-react";
import React, { useEffect, useState } from "react";

import {
  type AuthSession,
  type ProjectItem,
  attachProjectFile,
  bindProjectKnowledgeSpace,
  detachProjectFile,
  fetchLibraryFiles,
  fetchProjectFiles,
  fetchProjectKnowledgeSpaces,
  fetchProjectMembers,
  knowledgeApi,
  removeProjectMember,
  unbindProjectKnowledgeSpace,
  updateProject,
} from "@/lib/api";

export function ProjectDrawer({
  session,
  project,
  onClose,
  onProjectUpdated,
  onProjectArchived,
  onOpenProjectSettings,
}: {
  session: AuthSession;
  project: ProjectItem;
  onClose: () => void;
  onProjectUpdated: () => void;
  onProjectArchived: (projectId: string) => void;
  onOpenProjectSettings?: (projectId: string) => void;
}) {
  const queryClient = useQueryClient();
  const [nameDraft, setNameDraft] = useState(project.name);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setNameDraft(project.name);
  }, [project.project_id, project.name]);

  const scopeKey = [session.tenantId, session.principalId, project.project_id];

  const { data: projectFiles = [] } = useQuery({
    queryKey: ["project-files", ...scopeKey],
    queryFn: () => fetchProjectFiles(session, project.project_id),
  });

  const { data: libraryFiles = [] } = useQuery({
    queryKey: ["library", session.tenantId, session.principalId, session.workspaceId],
    queryFn: () => fetchLibraryFiles(session),
  });

  const { data: boundSpaces = [] } = useQuery({
    queryKey: ["project-spaces", ...scopeKey],
    queryFn: () => fetchProjectKnowledgeSpaces(session, project.project_id),
  });

  const { data: allSpaces = [] } = useQuery({
    queryKey: ["knowledge-spaces", session.tenantId, session.principalId],
    queryFn: () => knowledgeApi(session).spaces(),
  });

  const { data: members = [] } = useQuery({
    queryKey: ["project-members", ...scopeKey],
    queryFn: () => fetchProjectMembers(session, project.project_id),
  });

  const boundSpaceIds = new Set(boundSpaces.map((s) => s.space_id));
  const attachedFileIds = new Set(projectFiles.map((f) => f.file_id));
  const attachableFiles = libraryFiles.filter((f) => !attachedFileIds.has(f.file_id)).slice(0, 8);
  const bindableSpaces = allSpaces.filter((s) => !boundSpaceIds.has(s.space_id));

  const handleRename = async () => {
    const clean = nameDraft.trim();
    if (!clean || clean === project.name || busy) return;
    setBusy(true);
    try {
      await updateProject(session, project.project_id, { name: clean });
      onProjectUpdated();
    } finally {
      setBusy(false);
    }
  };

  const handleArchive = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await updateProject(session, project.project_id, { archived: true });
      onProjectArchived(project.project_id);
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      data-testid="project-drawer"
      aria-label="项目上下文与配置"
      className="fixed inset-y-0 right-0 z-40 flex h-full w-[min(360px,100vw)] shrink-0 flex-col border-l border-border bg-background shadow-xl lg:static lg:z-auto lg:w-[360px] lg:shadow-none"
    >
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <FolderKanban className="size-4 shrink-0 text-muted-foreground" />
          <span className="truncate text-sm font-semibold">项目配置</span>
        </div>
        <div className="flex items-center gap-1">
          {onOpenProjectSettings && (
            <button
              type="button"
              data-testid="project-drawer-open-settings"
              onClick={() => onOpenProjectSettings(project.project_id)}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs font-medium text-foreground transition-colors hover:bg-muted"
            >
              <Settings2 className="size-3.5" />
              <span>完整设置</span>
            </button>
          )}
          <button
            type="button"
            aria-label="关闭项目配置"
            onClick={onClose}
            className="rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto p-4 text-sm">
        {/* Name */}
        <section className="space-y-1.5">
          <div className="text-xs font-medium text-muted-foreground">项目名称</div>
          <div className="flex gap-2">
            <input
              type="text"
              value={nameDraft}
              onChange={(e) => setNameDraft(e.target.value)}
              onBlur={() => void handleRename()}
              className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm outline-none focus:border-foreground/40"
            />
          </div>
        </section>

        {/* Project Files */}
        <section className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <FileText className="size-3.5" />
            <span>项目文件（自动继承到新对话）</span>
          </div>
          {projectFiles.length === 0 ? (
            <div className="text-xs text-muted-foreground">暂无绑定文件</div>
          ) : (
            <div className="space-y-1">
              {projectFiles.map((f) => (
                <div key={f.file_id} className="flex items-center justify-between rounded-lg border border-border/70 px-2.5 py-1.5 text-xs">
                  <span className="truncate">{f.filename}</span>
                  <button
                    type="button"
                    aria-label={`移除文件 ${f.filename}`}
                    onClick={async () => {
                      await detachProjectFile(session, project.project_id, f.file_id);
                      await queryClient.invalidateQueries({ queryKey: ["project-files", ...scopeKey] });
                    }}
                    className="ml-2 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
          {attachableFiles.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-1">
              {attachableFiles.map((f) => (
                <button
                  key={f.file_id}
                  type="button"
                  onClick={async () => {
                    await attachProjectFile(session, project.project_id, f.file_id);
                    await queryClient.invalidateQueries({ queryKey: ["project-files", ...scopeKey] });
                  }}
                  className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <Plus className="size-3" />
                  <span className="max-w-[140px] truncate">{f.filename}</span>
                </button>
              ))}
            </div>
          )}
        </section>

        {/* Bound Knowledge Spaces */}
        <section className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <BookOpen className="size-3.5" />
            <span>关联知识来源</span>
          </div>
          {boundSpaces.length === 0 ? (
            <div className="text-xs text-muted-foreground">暂未绑定知识空间</div>
          ) : (
            <div className="space-y-1">
              {boundSpaces.map((sp) => (
                <div key={sp.space_id} className="flex items-center justify-between rounded-lg border border-border/70 px-2.5 py-1.5 text-xs">
                  <span className="truncate">
                    {sp.name}
                    {sp.visibility === "tenant" ? " · 组织共享" : ""}
                  </span>
                  <button
                    type="button"
                    aria-label={`解绑知识空间 ${sp.name}`}
                    onClick={async () => {
                      await unbindProjectKnowledgeSpace(session, project.project_id, sp.space_id);
                      await queryClient.invalidateQueries({ queryKey: ["project-spaces", ...scopeKey] });
                    }}
                    className="ml-2 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
          {bindableSpaces.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-1">
              {bindableSpaces.map((sp) => (
                <button
                  key={sp.space_id}
                  type="button"
                  onClick={async () => {
                    await bindProjectKnowledgeSpace(session, project.project_id, sp.space_id);
                    await queryClient.invalidateQueries({ queryKey: ["project-spaces", ...scopeKey] });
                  }}
                  className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <Plus className="size-3" />
                  <span>{sp.name}</span>
                </button>
              ))}
            </div>
          )}
        </section>

        {/* Project Members */}
        <section className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Users className="size-3.5" />
            <span>项目成员 ({members.length})</span>
          </div>
          <div className="space-y-1">
            {members.map((m) => (
              <div key={m.principal_id} className="flex items-center justify-between rounded-lg border border-border/70 px-2.5 py-1.5 text-xs">
                <span className="truncate">
                  {m.principal_id === session.principalId
                    ? `${session.displayName}（我）`
                    : m.display_name || m.email || m.principal_id}
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-muted-foreground">
                    {m.role === "project_owner"
                      ? "Owner"
                      : m.role === "project_admin"
                        ? "Admin"
                        : m.role === "editor"
                          ? "Editor"
                          : "Viewer"}
                  </span>
                  {m.principal_id !== session.principalId && (
                    <button
                      type="button"
                      aria-label={`移除成员 ${m.display_name || m.principal_id}`}
                      onClick={async () => {
                        await removeProjectMember(session, project.project_id, m.principal_id);
                        await queryClient.invalidateQueries({ queryKey: ["project-members", ...scopeKey] });
                      }}
                      className="text-muted-foreground hover:text-destructive"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Archive */}
        <section className="border-t border-border pt-4">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleArchive()}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-destructive/40 px-3 py-2 text-xs font-medium text-destructive transition-colors hover:bg-destructive/10 disabled:opacity-40"
          >
            <Archive className="size-3.5" />
            <span>归档项目</span>
          </button>
        </section>
      </div>
    </aside>
  );
}
