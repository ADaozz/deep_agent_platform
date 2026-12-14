"use client";

import { useQuery } from "@tanstack/react-query";
import { Boxes, ChevronDown, FileArchive, GitBranch, Loader2, ShieldCheck, Trash2, Upload } from "lucide-react";
import React, { useRef, useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import { type AuthSession, skillsApi } from "@/lib/api";

const SAMPLE_SKILL_MD = `---
name: release-notes
description: 按规范整理发布说明并检查遗漏项
---

# 执行步骤
1. 核对变更条目。
2. 按影响范围分组输出简明结论。
`;

export interface PanelScopeContext {
  scopeType: "organization" | "personal" | "project";
  projectId?: string | null;
  canManage?: boolean;
}

export function SkillsPanel({
  session,
  scopeContext,
}: {
  session: AuthSession | null;
  scopeContext?: PanelScopeContext;
}) {
  const [mode, setMode] = useState<"none" | "zip" | "upload" | "git">("none");
  const [scope, setScope] = useState<"personal" | "project" | "organization">(
    scopeContext?.scopeType ?? "personal",
  );
  const [skillMd, setSkillMd] = useState(SAMPLE_SKILL_MD);
  const [repoUrl, setRepoUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [subpath, setSubpath] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const zipInputRef = useRef<HTMLInputElement>(null);

  const effectiveScope: "personal" | "project" | "organization" = scopeContext?.scopeType ?? scope;
  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;

  const { data: rawSkills = [], isLoading, refetch } = useQuery({
    queryKey: ["skills", session?.tenantId, scopeContext?.scopeType ?? "all", effectiveProjectId ?? "none"],
    queryFn: () =>
      skillsApi(session!).list(
        scopeContext
          ? { scope: scopeContext.scopeType, project_id: effectiveProjectId }
          : undefined,
      ),
    enabled: !!session,
  });

  const skills = scopeContext
    ? rawSkills.filter((s) => {
        if (scopeContext.scopeType === "project") {
          return s.scope === "project" && s.project_id === effectiveProjectId;
        }
        return s.scope === scopeContext.scopeType;
      })
    : rawSkills;

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const autoSandboxVerify = async (skillId: string, label: string) => {
    try {
      const check = await skillsApi(session).test(skillId);
      setFeedback(check.ok ? `${label}已就绪` : `${label}已导入，但沙箱校验未通过`);
    } catch {
      setFeedback(`${label}已导入`);
    }
  };

  const handleUploadMd = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const res = await skillsApi(session).upload({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        files: { "SKILL.md": skillMd },
      });
      setMode("none");
      await refetch();
      await autoSandboxVerify(res.skill.skill_id, `技能「${res.skill.name}」`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "上传失败");
    } finally {
      setBusy(false);
    }
  };

  const handleImportZip = async (file: File | null) => {
    if (!file) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await skillsApi(session).importZip(file, effectiveScope, effectiveProjectId);
      setMode("none");
      await refetch();
      await autoSandboxVerify(res.skill.skill_id, `技能「${res.skill.name}」`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "导入失败");
    } finally {
      setBusy(false);
    }
  };

  const handleImportGit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const res = await skillsApi(session).importGit({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        repo_url: repoUrl.trim(),
        ref: gitRef.trim(),
        subpath: subpath.trim(),
      });
      setMode("none");
      setRepoUrl("");
      setGitRef("");
      setSubpath("");
      await refetch();
      await autoSandboxVerify(res.skill.skill_id, `技能「${res.skill.name}」`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "导入失败");
    } finally {
      setBusy(false);
    }
  };

  const handleToggle = async (skillId: string, nextEnabled: boolean) => {
    setFeedback(null);
    try {
      await skillsApi(session).update(skillId, { enabled: nextEnabled });
      await refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "更新失败");
    }
  };

  const handleTest = async (skillId: string) => {
    setTestingId(skillId);
    setFeedback(null);
    try {
      const res = await skillsApi(session).test(skillId);
      setFeedback(res.ok ? "沙箱只读校验通过" : "沙箱校验未通过，请检查技能包内容");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "沙箱测试失败");
    } finally {
      setTestingId(null);
    }
  };

  const handleDelete = async (skillId: string) => {
    setFeedback(null);
    try {
      await skillsApi(session).remove(skillId);
      await refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "删除失败");
    }
  };

  return (
    <div className="min-w-0 space-y-3" data-testid="skills-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">启用后的技能会由助手按任务自动识别使用</div>
        {canManage && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setMode(mode === "zip" ? "none" : "zip")}
              className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
            >
              <FileArchive className="size-3.5" />
              导入技能包
            </button>
            <button
              type="button"
              onClick={() => setMode(mode === "upload" ? "none" : "upload")}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted"
            >
              <Upload className="size-3.5" />
              编写规范
            </button>
            <button
              type="button"
              onClick={() => setMode(mode === "git" ? "none" : "git")}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted"
            >
              <GitBranch className="size-3.5" />
              Git
            </button>
          </div>
        )}
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {canManage && mode !== "none" && (
        <div className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium">
              {mode === "zip" ? "导入 ZIP 技能包" : mode === "upload" ? "编写技能说明" : "从 Git 固定版本导入"}
            </span>
            {!scopeContext ? (
              <div className="flex shrink-0 justify-end">
                <SelectMenu
                  ariaLabel="技能作用域"
                  value={scope}
                  onChange={(v) => setScope(v as "personal" | "organization")}
                  options={[
                    { value: "personal", label: "仅本人" },
                    { value: "organization", label: "组织共享" },
                  ]}
                />
              </div>
            ) : (
              <span className="rounded-md bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
                {scopeContext.scopeType === "organization"
                  ? "组织作用域"
                  : scopeContext.scopeType === "project"
                    ? "项目作用域"
                    : "个人作用域"}
              </span>
            )}
          </div>

          {mode === "zip" && (
            <div className="flex items-center gap-2">
              <input
                ref={zipInputRef}
                type="file"
                accept=".zip"
                onChange={(e) => void handleImportZip(e.target.files?.[0] ?? null)}
                className="text-xs file:mr-2 file:rounded-lg file:border file:border-border file:bg-background file:px-2.5 file:py-1 file:text-xs"
              />
              {busy && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
            </div>
          )}

          {mode === "upload" && (
            <form onSubmit={handleUploadMd} className="space-y-2">
              <textarea
                rows={6}
                value={skillMd}
                onChange={(e) => setSkillMd(e.target.value)}
                className="w-full rounded-lg border border-border bg-background p-2 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  保存
                </button>
              </div>
            </form>
          )}

          {mode === "git" && (
            <form onSubmit={handleImportGit} className="space-y-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <input
                  required
                  value={repoUrl}
                  onChange={(e) => setRepoUrl(e.target.value)}
                  placeholder="仓库地址（https://...）"
                  className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
                />
                <input
                  required
                  value={gitRef}
                  onChange={(e) => setGitRef(e.target.value)}
                  placeholder="固定 Commit / Tag"
                  className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
                />
                <input
                  value={subpath}
                  onChange={(e) => setSubpath(e.target.value)}
                  placeholder="子目录（可选）"
                  className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
                />
              </div>
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  导入
                </button>
              </div>
            </form>
          )}
        </div>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : skills.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          当前作用域暂无技能
        </div>
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {skills.map((skill) => {
            const isExpanded = expandedId === skill.skill_id;
            return (
              <div key={skill.skill_id} className="rounded-xl border border-border/80 px-3 py-2.5">
                <div className="flex items-center justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Boxes className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="truncate text-sm font-medium">{skill.name}</span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {skill.scope === "builtin"
                          ? "内置"
                          : skill.scope === "organization"
                            ? "组织"
                            : skill.scope === "project"
                              ? "项目"
                              : "个人"}
                      </span>
                    </div>
                    <div className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">{skill.description}</div>
                  </div>
                  {skill.scope !== "builtin" && canManage && (
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void handleToggle(skill.skill_id, !skill.enabled)}
                        className="rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                      >
                        {skill.enabled ? "已启用" : "已停用"}
                      </button>
                      <button
                        type="button"
                        aria-label={`详情 ${skill.name}`}
                        onClick={() => setExpandedId(isExpanded ? null : skill.skill_id)}
                        className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                      >
                        <ChevronDown className={`size-3.5 transition-transform ${isExpanded ? "rotate-180" : ""}`} />
                      </button>
                      <button
                        type="button"
                        aria-label={`删除 ${skill.name}`}
                        onClick={() => void handleDelete(skill.skill_id)}
                        className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  )}
                </div>
                {isExpanded && skill.scope !== "builtin" && (
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2 text-[11px] text-muted-foreground">
                    <span className="font-mono">版本：{skill.active_version.slice(0, 18)}</span>
                    <button
                      type="button"
                      disabled={testingId === skill.skill_id}
                      onClick={() => void handleTest(skill.skill_id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-foreground hover:bg-muted disabled:opacity-50"
                    >
                      {testingId === skill.skill_id ? (
                        <Loader2 className="size-3 animate-spin" />
                      ) : (
                        <ShieldCheck className="size-3" />
                      )}
                      沙箱校验
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
