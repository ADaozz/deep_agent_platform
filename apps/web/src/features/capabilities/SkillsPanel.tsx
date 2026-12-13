"use client";

import { useQuery } from "@tanstack/react-query";
import { Boxes, FileArchive, GitBranch, Loader2, ShieldCheck, Trash2, Upload } from "lucide-react";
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

export function SkillsPanel({ session }: { session: AuthSession | null }) {
  const [mode, setMode] = useState<"none" | "upload" | "zip" | "git">("none");
  const [scope, setScope] = useState<"personal" | "organization">("personal");
  const [skillMd, setSkillMd] = useState(SAMPLE_SKILL_MD);
  const [repoUrl, setRepoUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [subpath, setSubpath] = useState("");
  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const zipInputRef = useRef<HTMLInputElement>(null);

  const { data: skills = [], isLoading, refetch } = useQuery({
    queryKey: ["skills", session?.tenantId],
    queryFn: () => skillsApi(session!).list(),
    enabled: !!session,
  });

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const handleUploadMd = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      await skillsApi(session).upload({ scope, files: { "SKILL.md": skillMd } });
      setMode("none");
      await refetch();
      setFeedback("Skill 已上传并生成不可变版本");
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
      await skillsApi(session).importZip(file, scope);
      setMode("none");
      await refetch();
      setFeedback(`已导入 ZIP Skill：${file.name}`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "ZIP 导入失败");
    } finally {
      setBusy(false);
    }
  };

  const handleImportGit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      await skillsApi(session).importGit({
        scope,
        repo_url: repoUrl.trim(),
        ref: gitRef.trim(),
        subpath: subpath.trim(),
      });
      setMode("none");
      setRepoUrl("");
      setGitRef("");
      setSubpath("");
      await refetch();
      setFeedback("已从 Git 固定版本导入 Skill");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Git 导入失败");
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
      setFeedback(
        res.ok
          ? `沙箱校验通过：${res.mount_path}（只读保护已生效）`
          : `沙箱校验失败（可读=${String(res.readable)}，只读=${String(res.read_only_enforced)}）`,
      );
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
    <div className="space-y-3" data-testid="skills-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">遵循 Agent Skills 规范，只读挂载并按需披露</div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setMode(mode === "upload" ? "none" : "upload")}
            className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
          >
            <Upload className="size-3.5" />
            上传 SKILL.md
          </button>
          <button
            type="button"
            onClick={() => setMode(mode === "zip" ? "none" : "zip")}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted"
          >
            <FileArchive className="size-3.5" />
            ZIP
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
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {mode !== "none" && (
        <div className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium">
              {mode === "upload" ? "上传 SKILL.md" : mode === "zip" ? "导入 ZIP 技能包" : "从 Git 固定提交导入"}
            </span>
            <div className="w-32">
              <SelectMenu
                ariaLabel="技能作用域"
                value={scope}
                onChange={(v) => setScope(v as "personal" | "organization")}
                options={[
                  { value: "personal", label: "个人" },
                  { value: "organization", label: "组织共享" },
                ]}
              />
            </div>
          </div>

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
                  发布版本
                </button>
              </div>
            </form>
          )}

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

          {mode === "git" && (
            <form onSubmit={handleImportGit} className="space-y-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <input
                  required
                  value={repoUrl}
                  onChange={(e) => setRepoUrl(e.target.value)}
                  placeholder="仓库 URL（https://...）"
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
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {skills.map((skill) => (
            <div
              key={skill.skill_id}
              className="flex items-center justify-between gap-3 rounded-xl border border-border/80 px-3 py-2.5"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Boxes className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate text-sm font-medium">{skill.name}</span>
                  <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                    {skill.scope === "builtin" ? "内置" : skill.scope === "organization" ? "组织" : "个人"}
                  </span>
                  <span className="font-mono text-[10px] text-muted-foreground">
                    {skill.active_version.slice(0, 14)}
                  </span>
                </div>
                <div className="mt-0.5 truncate text-[11px] text-muted-foreground">{skill.description}</div>
              </div>
              {skill.scope !== "builtin" && (
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    disabled={testingId === skill.skill_id}
                    onClick={() => void handleTest(skill.skill_id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                  >
                    {testingId === skill.skill_id ? (
                      <Loader2 className="size-3 animate-spin" />
                    ) : (
                      <ShieldCheck className="size-3" />
                    )}
                    沙箱测试
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleToggle(skill.skill_id, !skill.enabled)}
                    className="rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                  >
                    {skill.enabled ? "已启用" : "已停用"}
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
          ))}
        </div>
      )}
    </div>
  );
}
