"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  FileArchive,
  FileCode2,
  GitBranch,
  History,
  Loader2,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import React, { useRef, useState } from "react";

import { type ModalComponentProps, useModalHost } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { Switch } from "@/components/ui/switch";
import {
  SkillMonogramTile,
  SourceBadge,
  StatusDotLine,
  formatBytes,
  formatShortDate,
  scopeLabel,
  skillSourceLabel,
} from "@/features/capabilities/ExtensionChrome";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import { type AuthSession, type SkillItem, skillsApi } from "@/lib/api";
import { cn } from "@/lib/utils";

export type AddSkillMode = "zip" | "git" | "upload";

const SAMPLE_SKILL_MD = `---
name: release-notes
description: 按规范整理发布说明并检查遗漏项
---

# 执行步骤
1. 核对变更条目。
2. 按影响范围分组输出简明结论。
`;

export interface AddSkillResult {
  feedback: string;
  tone: "success" | "neutral" | "error";
  changed: boolean;
}

export function AddSkillModal({
  session,
  scopeContext,
  initialMode = "zip",
  resolve,
  dismiss,
}: {
  session: AuthSession;
  scopeContext?: PanelScopeContext;
  initialMode?: AddSkillMode;
} & ModalComponentProps<AddSkillResult>) {
  const lockedScope = scopeContext?.scopeType;
  const effectiveProjectId = lockedScope === "project" ? (scopeContext?.projectId ?? null) : null;

  const [mode, setMode] = useState<AddSkillMode>(initialMode);
  const [scope, setScope] = useState<"personal" | "project" | "organization">(
    lockedScope ?? "personal",
  );
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [skillMd, setSkillMd] = useState(SAMPLE_SKILL_MD);
  const [repoUrl, setRepoUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [subpath, setSubpath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const effectiveScope: "personal" | "project" | "organization" = lockedScope ?? scope;

  const finishWithSandboxCheck = async (skillId: string, name: string) => {
    try {
      const check = await skillsApi(session).test(skillId);
      resolve({
        feedback: check.ok ? `技能「${name}」已安装并通过只读校验` : `技能「${name}」已安装，但沙箱校验未通过`,
        tone: check.ok ? "success" : "error",
        changed: true,
      });
    } catch {
      resolve({
        feedback: `技能「${name}」已安装`,
        tone: "neutral",
        changed: true,
      });
    }
  };

  const handleImportZip = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setBusy(true);
    setError(null);
    try {
      const res = await skillsApi(session).importZip(selectedFile, effectiveScope, effectiveProjectId);
      await finishWithSandboxCheck(res.skill.skill_id, res.skill.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "ZIP 技能包导入失败");
      setBusy(false);
    }
  };

  const handleImportGit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await skillsApi(session).importGit({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        repo_url: repoUrl.trim(),
        ref: gitRef.trim(),
        subpath: subpath.trim(),
      });
      await finishWithSandboxCheck(res.skill.skill_id, res.skill.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Git 技能导入失败");
      setBusy(false);
    }
  };

  const handleUploadMd = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await skillsApi(session).upload({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        files: { "SKILL.md": skillMd },
      });
      await finishWithSandboxCheck(res.skill.skill_id, res.skill.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存技能规范失败");
      setBusy(false);
    }
  };

  const tabs: Array<{ id: AddSkillMode; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { id: "zip", label: "ZIP 技能包", icon: FileArchive },
    { id: "git", label: "Git 仓库", icon: GitBranch },
    { id: "upload", label: "编写规范", icon: FileCode2 },
  ];

  return (
    <div className="min-w-0 space-y-4" data-testid="add-skill-modal">
      <div className="flex flex-wrap items-center justify-between gap-2 pr-8">
        <div>
          <h2 className="text-base font-semibold text-foreground">添加技能</h2>
          <p className="mt-0.5 text-xs text-muted-foreground">遵循 Agent Skills 规范，安装后在沙箱中只读挂载</p>
        </div>
        {!lockedScope ? (
          <div className="w-28">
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
          <SourceBadge>{scopeLabel(lockedScope)}</SourceBadge>
        )}
      </div>

      {/* Underline Mode Tabs */}
      <div role="tablist" aria-label="技能添加方式" className="flex items-center gap-5 border-b border-black/[0.08] dark:border-white/[0.1]">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={mode === id}
            onClick={() => {
              setMode(id);
              setError(null);
            }}
            className={cn(
              "relative -mb-px inline-flex items-center gap-1.5 border-b-2 pb-2 text-xs font-medium transition-colors",
              mode === id
                ? "border-foreground text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="size-3.5" />
            <span>{label}</span>
          </button>
        ))}
      </div>

      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-xl border border-destructive/25 bg-destructive/[0.08] px-3 py-2 text-xs text-destructive">
          <AlertCircle className="size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {mode === "zip" && (
        <form onSubmit={handleImportZip} className="space-y-4">
          <label
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const f = e.dataTransfer.files?.[0];
              if (f) setSelectedFile(f);
            }}
            className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-black/[0.16] bg-card px-4 py-8 text-center transition-colors hover:border-foreground/35 dark:border-white/[0.16] dark:bg-white/[0.03]"
          >
            <FileArchive className="size-6 text-muted-foreground" strokeWidth={1.5} />
            {selectedFile ? (
              <div className="space-y-0.5">
                <div className="text-xs font-medium text-foreground">{selectedFile.name}</div>
                <div className="text-[11px] text-muted-foreground">
                  {formatBytes(selectedFile.size) ?? ""} · 点击重新选择
                </div>
              </div>
            ) : (
              <div className="space-y-0.5">
                <div className="text-xs font-medium text-foreground">点击选择或拖拽 ZIP 技能包</div>
                <div className="text-[11px] text-muted-foreground">包内需包含符合规范的 SKILL.md 文件</div>
              </div>
            )}
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip"
              className="hidden"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={dismiss}
              className="h-8 rounded-lg px-3 text-xs text-muted-foreground hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.08]"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy || !selectedFile}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              导入并校验
            </button>
          </div>
        </form>
      )}

      {mode === "git" && (
        <form onSubmit={handleImportGit} className="space-y-3">
          <div className="space-y-3 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">仓库地址</label>
              <input
                required
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                placeholder="https://github.com/org/skills-repo.git"
                className="h-9 w-full rounded-lg border border-border bg-background px-3 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">固定 Commit / Tag</label>
                <input
                  required
                  value={gitRef}
                  onChange={(e) => setGitRef(e.target.value)}
                  placeholder="例如：v1.2.0 或 commit SHA"
                  className="h-9 w-full rounded-lg border border-border bg-background px-3 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">子目录（可选）</label>
                <input
                  value={subpath}
                  onChange={(e) => setSubpath(e.target.value)}
                  placeholder="例如：skills/release-notes"
                  className="h-9 w-full rounded-lg border border-border bg-background px-3 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={dismiss}
              className="h-8 rounded-lg px-3 text-xs text-muted-foreground hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.08]"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy || !repoUrl.trim() || !gitRef.trim()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              导入并校验
            </button>
          </div>
        </form>
      )}

      {mode === "upload" && (
        <form onSubmit={handleUploadMd} className="space-y-3">
          <div className="space-y-1.5 rounded-xl border border-black/[0.07] bg-card p-3 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="flex items-center justify-between px-0.5 text-[11px] text-muted-foreground">
              <span className="font-mono">SKILL.md</span>
              <span>包含 name、description 前置元数据</span>
            </div>
            <textarea
              rows={9}
              required
              value={skillMd}
              onChange={(e) => setSkillMd(e.target.value)}
              className="w-full resize-y rounded-lg border border-border bg-background p-3 font-mono text-xs leading-relaxed outline-none focus:border-foreground/40"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={dismiss}
              className="h-8 rounded-lg px-3 text-xs text-muted-foreground hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.08]"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy || !skillMd.trim()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存并校验
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

export function SkillDetailModal({
  session,
  skill: initialSkill,
  canManage,
  onChanged,
  resolve,
  dismiss,
}: {
  session: AuthSession;
  skill: SkillItem;
  canManage: boolean;
  onChanged: () => void | Promise<void>;
} & ModalComponentProps<void>) {
  const modal = useModalHost();
  const [skill, setSkill] = useState<SkillItem>(initialSkill);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copiedSha, setCopiedSha] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "error" | "neutral"; text: string } | null>(null);

  const isBuiltin = skill.scope === "builtin";
  const sourceTag = skillSourceLabel(skill.source_type, skill.scope);
  const canEdit = canManage && !isBuiltin;

  const { data: versions = [], isLoading: versionsLoading } = useQuery({
    queryKey: ["skill-versions", session.tenantId, skill.skill_id],
    queryFn: () => skillsApi(session).versions(skill.skill_id),
    enabled: !isBuiltin,
  });

  const handleToggle = async (next: boolean) => {
    setBusy(true);
    setNotice(null);
    try {
      const updated = await skillsApi(session).update(skill.skill_id, { enabled: next });
      setSkill((prev) => ({ ...prev, enabled: updated.enabled }));
      await onChanged();
      setNotice({ tone: "neutral", text: next ? "已启用技能" : "已停用技能" });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "状态更新失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchVersion = async (versionSha: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const updated = await skillsApi(session).update(skill.skill_id, { active_version: versionSha });
      setSkill((prev) => ({ ...prev, active_version: updated.active_version }));
      await onChanged();
      setNotice({ tone: "success", text: `已切换至版本 ${versionSha.slice(0, 14)}` });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "切换版本失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setNotice(null);
    try {
      const res = await skillsApi(session).test(skill.skill_id);
      setNotice(
        res.ok
          ? { tone: "success", text: `沙箱只读校验通过（${res.mount_path}）` }
          : { tone: "error", text: "沙箱校验未通过，请检查技能包结构与内容" },
      );
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "沙箱校验失败" });
    } finally {
      setTesting(false);
    }
  };

  const handleDelete = async () => {
    const ok = await modal.confirm({
      title: `卸载「${skill.name}」？`,
      description: "卸载后该技能将从当前作用域移除，不再自动挂载到后续对话任务。",
      action: "卸载技能",
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await skillsApi(session).remove(skill.skill_id);
      await onChanged();
      resolve();
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "卸载失败" });
      setBusy(false);
    }
  };

  const copyVersion = async () => {
    try {
      await navigator.clipboard?.writeText(skill.active_version);
      setCopiedSha(true);
      window.setTimeout(() => setCopiedSha(false), 1500);
    } catch {
      // Ignore clipboard failure in restricted contexts.
    }
  };

  return (
    <div className="min-w-0 space-y-4" data-testid="skill-detail-modal">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 pr-10">
        <div className="flex min-w-0 items-start gap-3">
          <SkillMonogramTile name={skill.name} slug={skill.slug} dimmed={!skill.enabled} size="lg" />
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <h2 className="truncate text-base font-semibold text-foreground">{skill.name}</h2>
              <SourceBadge>{scopeLabel(skill.scope)}</SourceBadge>
              {sourceTag && sourceTag !== scopeLabel(skill.scope) && (
                <SourceBadge>{sourceTag}</SourceBadge>
              )}
            </div>
            <StatusDotLine
              tone={skill.enabled ? "connected" : "muted"}
              label={skill.enabled ? (isBuiltin ? "平台内置 · 自动按需加载" : "已启用 · 自动按需加载") : "已停用"}
              muted={!skill.enabled}
            />
          </div>
        </div>
        {canEdit && (
          <Switch
            aria-label={skill.enabled ? "停用技能" : "启用技能"}
            checked={skill.enabled}
            disabled={busy}
            onCheckedChange={(checked) => void handleToggle(checked)}
          />
        )}
      </div>

      {/* Description & Specification */}
      <div className="space-y-3 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        <p className="text-xs leading-relaxed text-foreground/90 [overflow-wrap:anywhere]">
          {skill.description}
        </p>

        <dl className="grid grid-cols-1 gap-2 border-t border-border/60 pt-3 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-[11px] text-muted-foreground">当前版本</dt>
            <dd className="mt-0.5 flex items-center gap-1.5 font-mono text-[11px] text-foreground">
              <span className="truncate">{skill.active_version.slice(0, 22)}</span>
              <button
                type="button"
                aria-label="复制版本哈希"
                onClick={() => void copyVersion()}
                className="inline-flex size-5 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                {copiedSha ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
              </button>
            </dd>
          </div>
          {skill.source_ref && (
            <div>
              <dt className="text-[11px] text-muted-foreground">来源引用</dt>
              <dd className="mt-0.5 truncate font-mono text-[11px] text-foreground" title={skill.source_ref}>
                {skill.source_ref}
              </dd>
            </div>
          )}
          {skill.license && (
            <div>
              <dt className="text-[11px] text-muted-foreground">许可证</dt>
              <dd className="mt-0.5 text-[11px] text-foreground">{skill.license}</dd>
            </div>
          )}
          {skill.compatibility && (
            <div className="sm:col-span-2">
              <dt className="text-[11px] text-muted-foreground">运行环境要求</dt>
              <dd className="mt-0.5 text-[11px] leading-relaxed text-foreground/85 [overflow-wrap:anywhere]">
                {skill.compatibility}
              </dd>
            </div>
          )}
        </dl>

        {skill.allowed_tools.length > 0 && (
          <div className="space-y-1.5 border-t border-border/60 pt-3">
            <div className="text-[11px] text-muted-foreground">声明工具权限</div>
            <div className="flex flex-wrap gap-1">
              {skill.allowed_tools.map((t) => (
                <SourceBadge key={t} className="font-mono">
                  {t}
                </SourceBadge>
              ))}
            </div>
          </div>
        )}
      </div>

      {notice && (
        <div
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-xl border px-3 py-2 text-xs",
            notice.tone === "success"
              ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
              : notice.tone === "error"
                ? "border-destructive/25 bg-destructive/[0.08] text-destructive"
                : "border-black/[0.08] bg-card text-foreground dark:border-white/[0.1] dark:bg-white/[0.04]",
          )}
        >
          {notice.tone === "success" ? (
            <CheckCircle2 className="size-3.5 shrink-0" />
          ) : notice.tone === "error" ? (
            <AlertCircle className="size-3.5 shrink-0" />
          ) : null}
          <span className="min-w-0 break-words">{notice.text}</span>
        </div>
      )}

      {/* Sandbox Verification */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        <div className="min-w-0">
          <div className="text-xs font-medium text-foreground">沙箱只读校验</div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">验证技能快照可在隔离环境中只读挂载</div>
        </div>
        <button
          type="button"
          disabled={testing}
          onClick={() => void handleTest()}
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 text-xs font-medium transition-colors hover:bg-muted disabled:opacity-50"
        >
          {testing ? <Loader2 className="size-3.5 animate-spin" /> : <ShieldCheck className="size-3.5" />}
          沙箱校验
        </button>
      </div>

      {/* Immutable Version History (non-builtin) */}
      {!isBuiltin && (
        <div className="space-y-2 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
          <div className="flex items-center gap-1.5 text-xs font-medium text-foreground">
            <History className="size-3.5 text-muted-foreground" />
            版本记录
          </div>
          {versionsLoading ? (
            <div className="py-3 text-center text-[11px] text-muted-foreground">加载中...</div>
          ) : versions.length === 0 ? (
            <div className="py-2 text-[11px] text-muted-foreground">暂无更多版本记录</div>
          ) : (
            <div className="max-h-40 divide-y divide-border/50 overflow-y-auto pr-1">
              {versions.map((ver) => {
                const isActive = ver.version_sha256 === skill.active_version;
                return (
                  <div key={ver.version_sha256} className="flex items-center justify-between gap-2 py-2 text-xs">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate font-mono text-[11px] text-foreground">
                          {ver.version_sha256.slice(0, 16)}
                        </span>
                        {isActive && <SourceBadge>当前</SourceBadge>}
                        {ver.source_type && (
                          <span className="text-[10px] text-muted-foreground">{skillSourceLabel(ver.source_type)}</span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[10.5px] text-muted-foreground">
                        {formatShortDate(ver.created_at) ?? ""}
                        {ver.size_bytes > 0 && ` · ${formatBytes(ver.size_bytes)}`}
                        {ver.file_list.length > 0 && ` · ${ver.file_list.length} 个文件`}
                      </div>
                    </div>
                    {canEdit && !isActive && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleSwitchVersion(ver.version_sha256)}
                        className="shrink-0 rounded-lg border border-border bg-background px-2 py-1 text-[11px] font-medium hover:bg-muted disabled:opacity-50"
                      >
                        切换
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Footer */}
      <div className="flex items-center justify-between gap-2 pt-1">
        {canEdit ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleDelete()}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs text-destructive transition-colors hover:bg-destructive/10 disabled:opacity-50"
          >
            <Trash2 className="size-3.5" />
            卸载技能
          </button>
        ) : (
          <span className="text-[11px] text-muted-foreground">
            {isBuiltin ? "平台内置技能不可卸载" : "当前作用域仅支持查看"}
          </span>
        )}
        <button
          type="button"
          onClick={dismiss}
          className="h-8 rounded-lg border border-border bg-card px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:bg-white/[0.06]"
        >
          完成
        </button>
      </div>
    </div>
  );
}
