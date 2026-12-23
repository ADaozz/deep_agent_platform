"use client";

import { useQuery } from "@tanstack/react-query";
import { Boxes, FileArchive, FileCode2, GitBranch, Search } from "lucide-react";
import React, { useMemo, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { Switch } from "@/components/ui/switch";
import {
  ExtensionFeedbackBanner,
  ExtensionGrid,
  ExtensionSectionHeader,
  ExtensionSkeletonGrid,
  ExtensionToolbar,
  SkillMonogramTile,
  SourceBadge,
  StatusDotLine,
  scopeLabel,
  skillSourceLabel,
} from "@/features/capabilities/ExtensionChrome";
import { AddSkillModal, type AddSkillMode, SkillDetailModal } from "@/features/capabilities/SkillModals";
import { type AuthSession, type SkillItem, skillsApi } from "@/lib/api";
import { cn } from "@/lib/utils";

export interface PanelScopeContext {
  scopeType: "organization" | "personal" | "project";
  projectId?: string | null;
  canManage?: boolean;
}

const IMPORT_METHODS: Array<{
  mode: AddSkillMode;
  title: string;
  description: string;
  action: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  {
    mode: "zip",
    title: "导入 ZIP 技能包",
    description: "上传符合 Agent Skills 规范的压缩包，自动验证并只读挂载",
    action: "导入",
    icon: FileArchive,
  },
  {
    mode: "git",
    title: "从 Git 仓库导入",
    description: "绑定仓库地址与固定 Commit 或 Tag，支持指定子目录导入",
    action: "导入",
    icon: GitBranch,
  },
  {
    mode: "upload",
    title: "编写技能规范",
    description: "在线编写 SKILL.md 前置元数据与执行步骤，即时发布版本",
    action: "创建",
    icon: FileCode2,
  },
];

function matchSkill(query: string, skill: SkillItem): boolean {
  if (!query) return true;
  const hay = [skill.name, skill.slug, skill.description, skill.source_type, skill.source_ref]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return hay.includes(query);
}

export function SkillsPanel({
  session,
  scopeContext,
  headerTabs,
}: {
  session: AuthSession | null;
  scopeContext?: PanelScopeContext;
  headerTabs?: React.ReactNode;
}) {
  const modal = useModalHost();
  const [search, setSearch] = useState("");
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error" | "neutral"; message: string } | null>(null);

  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;

  const {
    data: rawSkills = [],
    isLoading,
    error,
    refetch,
  } = useQuery({
    queryKey: ["skills", session?.tenantId, scopeContext?.scopeType ?? "all", effectiveProjectId ?? "none"],
    queryFn: () =>
      skillsApi(session!).list(
        scopeContext
          ? { scope: scopeContext.scopeType, project_id: effectiveProjectId }
          : undefined,
      ),
    enabled: !!session,
  });

  const skills = useMemo(() => {
    const scoped = scopeContext
      ? rawSkills.filter((s) => {
          if (scopeContext.scopeType === "project") {
            return s.scope === "project" && s.project_id === effectiveProjectId;
          }
          return s.scope === scopeContext.scopeType;
        })
      : rawSkills;

    return [...scoped].sort((a, b) => {
      if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
      const scopeRank = (s: string) => (s === "builtin" ? 0 : s === "organization" ? 1 : s === "project" ? 2 : 3);
      const sd = scopeRank(a.scope) - scopeRank(b.scope);
      if (sd !== 0) return sd;
      return a.name.localeCompare(b.name, "zh-CN");
    });
  }, [rawSkills, scopeContext, effectiveProjectId]);

  const query = search.trim().toLowerCase();
  const filteredSkills = useMemo(() => skills.filter((s) => matchSkill(query, s)), [skills, query]);
  const filteredImportMethods = useMemo(
    () =>
      query
        ? IMPORT_METHODS.filter((m) => `${m.title} ${m.description} ${m.mode}`.toLowerCase().includes(query))
        : IMPORT_METHODS,
    [query],
  );

  const openAddSkill = async (initialMode: AddSkillMode = "zip") => {
    if (!session) return;
    const res = await modal.open(AddSkillModal, { session, scopeContext, initialMode });
    if (res?.changed) {
      await refetch();
      setFeedback({ tone: res.tone, message: res.feedback });
    }
  };

  const openSkillDetail = async (skill: SkillItem) => {
    if (!session) return;
    await modal.open(SkillDetailModal, {
      session,
      skill,
      canManage,
      onChanged: async () => {
        await refetch();
      },
    });
  };

  const handleToggle = async (skill: SkillItem, nextEnabled: boolean) => {
    if (!session) return;
    setTogglingId(skill.skill_id);
    setFeedback(null);
    try {
      await skillsApi(session).update(skill.skill_id, { enabled: nextEnabled });
      await refetch();
    } catch (err) {
      setFeedback({ tone: "error", message: err instanceof Error ? err.message : "状态更新失败" });
    } finally {
      setTogglingId(null);
    }
  };

  if (!session) {
    return <div className="py-10 text-center text-xs text-muted-foreground">请先登录</div>;
  }

  return (
    <div className="@container min-w-0 space-y-5 pb-1" data-testid="skills-panel">
      <ExtensionToolbar
        left={headerTabs}
        searchQuery={search}
        onSearchChange={setSearch}
        searchPlaceholder="搜索技能"
        actionLabel={canManage ? "添加技能" : undefined}
        onAction={canManage ? () => void openAddSkill("zip") : undefined}
      />

      {feedback && (
        <ExtensionFeedbackBanner
          tone={feedback.tone}
          message={feedback.message}
          onDismiss={() => setFeedback(null)}
        />
      )}

      {error && (
        <ExtensionFeedbackBanner
          tone="error"
          message={error instanceof Error ? error.message : "无法加载技能列表"}
          onRetry={() => void refetch()}
        />
      )}

      {/* Section 1: Installed Skills */}
      <section className="space-y-2.5" aria-label="已添加的技能">
        <ExtensionSectionHeader title="已添加" count={filteredSkills.length} />

        {isLoading ? (
          <ExtensionSkeletonGrid count={3} />
        ) : filteredSkills.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed border-black/[0.12] bg-card/50 px-4 py-7 text-center dark:border-white/[0.12] dark:bg-white/[0.02]">
            {query ? (
              <>
                <Search className="size-4 text-muted-foreground/60" />
                <p className="text-xs text-muted-foreground">未找到匹配的技能</p>
              </>
            ) : (
              <>
                <Boxes className="size-4 text-muted-foreground/60" />
                <p className="text-xs text-muted-foreground">
                  {canManage ? "当前作用域暂无技能，可通过下方方式导入或创建" : "当前作用域暂无可用技能"}
                </p>
              </>
            )}
          </div>
        ) : (
          <ExtensionGrid>
            {filteredSkills.map((skill) => {
              const isBuiltin = skill.scope === "builtin";
              const sourceTag = skillSourceLabel(skill.source_type, skill.scope);
              const badgeText = isBuiltin
                ? "内置"
                : !scopeContext && skill.scope !== "personal"
                  ? scopeLabel(skill.scope)
                  : sourceTag && sourceTag !== "自定义"
                    ? sourceTag
                    : null;

              return (
                <div
                  key={skill.skill_id}
                  role="button"
                  tabIndex={0}
                  data-testid={`skill-card-${skill.slug}`}
                  onClick={() => void openSkillDetail(skill)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      void openSkillDetail(skill);
                    }
                  }}
                  className={cn(
                    "group flex min-h-[84px] cursor-pointer items-center gap-3 rounded-xl border border-black/[0.07] bg-card p-3.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:border-white/[0.08] dark:bg-white/[0.04]",
                    "hover:border-black/[0.16] hover:bg-white dark:hover:border-white/[0.18] dark:hover:bg-white/[0.07]",
                    !skill.enabled && "bg-card/70 dark:bg-white/[0.025]",
                  )}
                >
                  <SkillMonogramTile
                    name={skill.name}
                    slug={skill.slug}
                    dimmed={!skill.enabled}
                  />

                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span
                        className={cn(
                          "truncate text-[13.5px] font-semibold leading-snug",
                          skill.enabled ? "text-foreground" : "text-muted-foreground",
                        )}
                      >
                        {skill.name}
                      </span>
                      {badgeText && <SourceBadge>{badgeText}</SourceBadge>}
                    </div>
                    {!skill.enabled && (
                      <StatusDotLine tone="muted" label="已停用" muted />
                    )}
                    <p
                      className={cn(
                        "text-[11.5px] leading-[1.45] text-muted-foreground",
                        skill.enabled ? "line-clamp-2" : "line-clamp-1",
                      )}
                    >
                      {skill.description || "未提供技能说明"}
                    </p>
                  </div>

                  {!isBuiltin && canManage && (
                    <div
                      className="shrink-0 pl-1"
                      onClick={(e) => e.stopPropagation()}
                      onKeyDown={(e) => e.stopPropagation()}
                    >
                      <Switch
                        aria-label={`${skill.enabled ? "停用" : "启用"} ${skill.name}`}
                        checked={skill.enabled}
                        disabled={togglingId === skill.skill_id}
                        onCheckedChange={(checked) => void handleToggle(skill, checked)}
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </ExtensionGrid>
        )}
      </section>

      {/* Section 2: Real Skill Addition / Import Entry Points */}
      {canManage && filteredImportMethods.length > 0 && (
        <section
          className="space-y-3 border-t border-black/[0.07] pt-5 dark:border-white/[0.08]"
          aria-label="添加与导入技能"
        >
          <ExtensionSectionHeader title="可以添加" count={filteredImportMethods.length} />

          <ExtensionGrid>
            {filteredImportMethods.map(({ mode, title, description, action, icon: Icon }) => (
              <div
                key={mode}
                data-testid={`skill-import-card-${mode}`}
                className="flex min-h-[84px] items-center gap-3 rounded-xl border border-black/[0.07] bg-card p-3.5 transition-colors hover:border-black/[0.14] dark:border-white/[0.08] dark:bg-white/[0.04] dark:hover:border-white/[0.16]"
              >
                <div className="flex size-10 shrink-0 items-center justify-center rounded-[10px] border border-black/[0.06] bg-muted/60 text-foreground/75 dark:border-white/[0.08] dark:bg-white/[0.06] dark:text-foreground/85">
                  <Icon className="size-4.5" />
                </div>
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="truncate text-[13.5px] font-semibold text-foreground">{title}</div>
                  <p className="line-clamp-2 text-[11.5px] leading-[1.45] text-muted-foreground">
                    {description}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void openAddSkill(mode)}
                  className="h-7 shrink-0 rounded-lg border border-black/[0.12] bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:border-white/[0.14] dark:bg-white/[0.06] dark:hover:bg-white/[0.12]"
                >
                  {action}
                </button>
              </div>
            ))}
          </ExtensionGrid>
        </section>
      )}
    </div>
  );
}
