"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, MessageSquarePlus, Sparkles } from "lucide-react";
import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { FALLBACK_GROUP_TEAMS } from "@/features/groups/presets";
import { type AuthSession, type ProjectItem, groupsApi } from "@/lib/api";

export interface CreateGroupResult {
  name: string;
  teamId: string | null;
  scope: "personal" | "project" | "organization";
  projectId: string | null;
}

export function CreateGroupModal({
  session,
  projects = [],
  isOrgSpace = false,
  defaultScope,
  defaultProjectId = null,
  resolve,
  dismiss,
}: {
  session?: AuthSession | null;
  projects?: ProjectItem[];
  isOrgSpace?: boolean;
  defaultScope?: "personal" | "project" | "organization";
  defaultProjectId?: string | null;
} & ModalComponentProps<CreateGroupResult>) {
  const initialScope: "personal" | "project" | "organization" =
    defaultScope ?? (defaultProjectId ? "project" : isOrgSpace ? "organization" : "personal");
  const [selectedTeamId, setSelectedTeamId] = useState<string | null>("engineering");
  const [name, setName] = useState("研发团队");
  const [nameEdited, setNameEdited] = useState(false);
  const [scopeChoice, setScopeChoice] = useState<string>(
    initialScope === "project" && defaultProjectId
      ? `project:${defaultProjectId}`
      : initialScope,
  );

  const scopeOptions = [
    ...(isOrgSpace ? [{ value: "organization", label: "组织范围（跨部门协作群）" }] : []),
    { value: "personal", label: "个人范围（仅个人 Agent 团队）" },
    ...projects.map((p) => ({ value: `project:${p.project_id}`, label: `项目 · ${p.name}` })),
  ];

  const resolvedScope = (): { scope: "personal" | "project" | "organization"; projectId: string | null } => {
    if (scopeChoice.startsWith("project:")) {
      return { scope: "project", projectId: scopeChoice.slice("project:".length) };
    }
    if (scopeChoice === "organization") {
      return { scope: "organization", projectId: null };
    }
    return { scope: "personal", projectId: null };
  };

  const { data: presets } = useQuery({
    queryKey: ["group-presets", session?.tenantId, session?.principalId],
    queryFn: () => groupsApi(session!).presets(),
    enabled: !!session,
    staleTime: 60_000,
  });

  const teams = [
    ...(presets?.custom_teams ?? []),
    ...(presets?.teams ?? FALLBACK_GROUP_TEAMS),
  ];

  const handleSelectTeam = (teamId: string | null) => {
    setSelectedTeamId(teamId);
    if (!nameEdited) {
      if (teamId === null) {
        setName("新协作群组");
      } else {
        const found = teams.find((t) => t.team_id === teamId);
        if (found) setName(found.name);
      }
    }
  };

  return (
    <form
      data-testid="create-group-modal"
      className="min-w-0 space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const clean = name.trim();
        if (clean) {
          const { scope, projectId } = resolvedScope();
          resolve({ name: clean, teamId: selectedTeamId, scope, projectId });
        }
      }}
    >
      <div className="pr-8">
        <h2 className="text-base font-semibold text-foreground">新建群聊</h2>
      </div>

      <div className="space-y-1.5">
        <label className="text-xs font-medium text-muted-foreground">群组名称</label>
        <input
          type="text"
          autoFocus
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            setNameEdited(true);
          }}
          placeholder="输入群组名称"
          className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:border-foreground/40"
        />
      </div>

      {scopeOptions.length > 1 && (
        <div className="space-y-1.5">
          <label className="text-xs font-medium text-muted-foreground">归属范围</label>
          <SelectMenu
            ariaLabel="群聊归属范围"
            value={scopeChoice}
            onChange={setScopeChoice}
            options={scopeOptions}
          />
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <Sparkles className="size-3.5" />
          选择初始团队
        </div>
        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          {teams.map((team) => {
            const active = selectedTeamId === team.team_id;
            return (
              <button
                key={team.team_id}
                type="button"
                aria-pressed={active}
                onClick={() => handleSelectTeam(team.team_id)}
                className={`flex flex-col items-start rounded-xl border p-2.5 text-left transition-colors ${
                  active
                    ? "border-indigo-500/70 bg-indigo-500/10"
                    : "border-border/80 bg-background/60 hover:bg-muted/60"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-1">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate text-xs font-medium text-foreground">{team.name}</span>
                    {team.source === "custom" && (
                      <span className="shrink-0 rounded bg-indigo-500/12 px-1 py-0.25 text-[10px] font-medium text-indigo-600 dark:text-indigo-400">
                        自建
                      </span>
                    )}
                  </div>
                  {active && <Check className="size-3.5 shrink-0 text-indigo-500" />}
                </div>
                <span className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">
                  {team.role_names.join(" · ")}
                </span>
                <span className="mt-0.5 line-clamp-1 text-[10px] text-muted-foreground/75">{team.goal}</span>
              </button>
            );
          })}
        </div>

        <button
          type="button"
          aria-pressed={selectedTeamId === null}
          onClick={() => handleSelectTeam(null)}
          className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition-colors ${
            selectedTeamId === null
              ? "border-indigo-500/70 bg-indigo-500/10 text-foreground"
              : "border-border/80 bg-background/60 text-muted-foreground hover:bg-muted/60 hover:text-foreground"
          }`}
        >
          <span className="inline-flex items-center gap-2 font-medium">
            <MessageSquarePlus className="size-3.5" />
            空白群聊（稍后手动添加成员）
          </span>
          {selectedTeamId === null && <Check className="size-3.5 text-indigo-500" />}
        </button>
      </div>

      <div className="flex justify-end gap-2 pt-1">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-1.5 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          取消
        </button>
        <button
          type="submit"
          disabled={!name.trim()}
          className="rounded-xl bg-foreground px-4 py-1.5 text-sm font-medium text-background disabled:opacity-40"
        >
          {selectedTeamId ? "开始对话" : "创建"}
        </button>
      </div>
    </form>
  );
}
