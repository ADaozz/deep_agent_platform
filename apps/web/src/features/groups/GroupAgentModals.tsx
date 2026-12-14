"use client";

import { useQuery } from "@tanstack/react-query";
import { Bot, Check, Loader2, Plus } from "lucide-react";
import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { FALLBACK_GROUP_ROLES, FALLBACK_GROUP_TEAMS } from "@/features/groups/presets";
import {
  type AuthSession,
  type GroupAgentItem,
  type GroupRolePreset,
  type GroupTeamPreset,
  connectorsApi,
  fetchModels,
  groupsApi,
  knowledgeApi,
  skillsApi,
} from "@/lib/api";

type AddTab = "team" | "role" | "custom";

export function AddGroupAgentModal({
  session,
  groupId,
  existingAgents,
  resolve,
  dismiss,
}: {
  session: AuthSession;
  groupId: string;
  existingAgents: GroupAgentItem[];
} & ModalComponentProps<boolean>) {
  const [tab, setTab] = useState<AddTab>("team");
  const [customName, setCustomName] = useState("");
  const [customRole, setCustomRole] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addedNames, setAddedNames] = useState<Set<string>>(
    () => new Set(existingAgents.map((a) => a.name.trim().toLowerCase())),
  );

  const { data: presets } = useQuery({
    queryKey: ["group-presets", session.tenantId],
    queryFn: () => groupsApi(session).presets(),
    staleTime: 300_000,
  });

  const roles = presets?.roles ?? FALLBACK_GROUP_ROLES;
  const teams = presets?.teams ?? FALLBACK_GROUP_TEAMS;

  const handleApplyTeam = async (team: GroupTeamPreset) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).applyTeamPreset(groupId, team.team_id);
      resolve(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加团队失败");
    } finally {
      setBusy(false);
    }
  };

  const handleAddRole = async (role: GroupRolePreset) => {
    const key = role.name.trim().toLowerCase();
    if (busy || addedNames.has(key)) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).addAgent(groupId, {
        name: role.name,
        role_description: role.role_description,
        is_default: false,
      });
      setAddedNames((prev) => new Set(prev).add(key));
      resolve(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加角色失败");
    } finally {
      setBusy(false);
    }
  };

  const handleAddCustom = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = customName.trim();
    if (!clean || busy) return;
    if (addedNames.has(clean.toLowerCase())) {
      setError(`已存在同名成员「${clean}」`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).addAgent(groupId, {
        name: clean,
        role_description: customRole.trim(),
        is_default: false,
      });
      resolve(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加成员失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-w-0 space-y-4" data-testid="add-group-agent-modal">
      <div className="flex items-center gap-2 pr-8">
        <Bot className="size-4 text-muted-foreground" />
        <h2 className="text-base font-semibold">添加成员</h2>
      </div>

      <div
        role="tablist"
        aria-label="添加成员方式"
        className="grid grid-cols-3 gap-1 rounded-xl bg-black/[0.06] p-1 text-xs font-medium dark:bg-muted"
      >
        {(
          [
            { id: "team", label: "团队" },
            { id: "role", label: "角色" },
            { id: "custom", label: "自定义" },
          ] as const
        ).map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            onClick={() => {
              setTab(item.id);
              setError(null);
            }}
            className={`rounded-lg py-1.5 transition-colors ${
              tab === item.id
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {error && <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{error}</p>}

      {tab === "team" && (
        <div role="tabpanel" className="space-y-2">
          {teams.map((team) => {
            const allPresent = team.role_names.every((n) => addedNames.has(n.toLowerCase()));
            return (
              <button
                key={team.team_id}
                type="button"
                disabled={busy || allPresent}
                onClick={() => void handleApplyTeam(team)}
                className="flex w-full items-center justify-between gap-3 rounded-xl border border-border/80 bg-background/60 px-3.5 py-2.5 text-left transition-colors hover:bg-muted/60 disabled:opacity-50"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-foreground">{team.name}</span>
                    <span className="truncate text-[11px] text-muted-foreground">
                      {team.role_names.join(" · ")}
                    </span>
                  </div>
                  <p className="mt-0.5 truncate text-[11px] text-muted-foreground/80">{team.goal}</p>
                </div>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {allPresent ? <Check className="size-4" /> : busy ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {tab === "role" && (
        <div role="tabpanel" className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          {roles.map((role) => {
            const added = addedNames.has(role.name.toLowerCase());
            return (
              <button
                key={role.role_id}
                type="button"
                disabled={busy || added}
                onClick={() => void handleAddRole(role)}
                className="flex items-start justify-between gap-2 rounded-xl border border-border/80 bg-background/60 px-3 py-2.5 text-left transition-colors hover:bg-muted/60 disabled:opacity-50"
              >
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-medium text-foreground">{role.name}</div>
                  <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">{role.role_description}</p>
                </div>
                <span className="mt-0.5 shrink-0 text-muted-foreground">
                  {added ? <Check className="size-3.5" /> : <Plus className="size-3.5" />}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {tab === "custom" && (
        <form role="tabpanel" onSubmit={(e) => void handleAddCustom(e)} className="space-y-3">
          <div className="space-y-1">
            <label className="text-xs text-muted-foreground">名称</label>
            <input
              type="text"
              autoFocus
              required
              value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder="例如：架构师、法务顾问"
              className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:border-foreground/40"
            />
          </div>
          <div className="space-y-1">
            <label className="text-xs text-muted-foreground">职责描述</label>
            <textarea
              rows={3}
              value={customRole}
              onChange={(e) => setCustomRole(e.target.value)}
              placeholder="简述该成员在群组中负责的工作重点"
              className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:border-foreground/40"
            />
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={dismiss}
              className="rounded-xl px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy || !customName.trim()}
              className="inline-flex items-center gap-1 rounded-xl bg-foreground px-3.5 py-1.5 text-xs font-medium text-background disabled:opacity-40"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              添加
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

export function EditGroupAgentModal({
  session,
  groupId,
  agent,
  resolve,
  dismiss,
}: {
  session: AuthSession;
  groupId: string;
  agent: GroupAgentItem;
} & ModalComponentProps<boolean>) {
  const [name, setName] = useState(agent.name);
  const [roleDesc, setRoleDesc] = useState(agent.role_description);
  const [modelId, setModelId] = useState(agent.model_id || "default");
  const [skillIds, setSkillIds] = useState<string[]>(agent.skill_ids ?? []);
  const [connectorIds, setConnectorIds] = useState<string[]>(agent.connector_ids ?? []);
  const [spaceIds, setSpaceIds] = useState<string[]>(agent.knowledge_space_ids ?? []);
  const [isDefault, setIsDefault] = useState(agent.is_default);
  const [enabled, setEnabled] = useState(agent.enabled);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: models = [] } = useQuery({
    queryKey: ["models", session.tenantId],
    queryFn: () => fetchModels(session),
    staleTime: 60_000,
  });

  const { data: skills = [] } = useQuery({
    queryKey: ["skills", session.tenantId],
    queryFn: () => skillsApi(session).list(),
    staleTime: 60_000,
  });

  const { data: connectorBundles = [] } = useQuery({
    queryKey: ["connector-installations", session.tenantId],
    queryFn: () => connectorsApi(session).listInstallations(),
    staleTime: 60_000,
  });

  const { data: spaces = [] } = useQuery({
    queryKey: ["knowledge-spaces", session.tenantId],
    queryFn: () => knowledgeApi(session).spaces(),
    staleTime: 60_000,
  });

  const allowedSkills = skills.filter((s) => s.enabled && (s.scope === "builtin" || s.scope === "organization"));
  const orgConnectors = connectorBundles.filter(
    (b) => b.installation.enabled && !b.installation.revoked_at && b.installation.scope === "organization",
  );
  const orgSpaces = spaces.filter((s) => s.visibility === "tenant");

  const toggleItem = (list: string[], id: string, setter: React.Dispatch<React.SetStateAction<string[]>>) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).updateAgent(groupId, agent.agent_id, {
        name: name.trim(),
        role_description: roleDesc.trim(),
        model_id: modelId || "default",
        skill_ids: skillIds,
        connector_ids: connectorIds,
        knowledge_space_ids: spaceIds,
        is_default: isDefault,
        enabled,
      });
      resolve(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void handleSave(e)} className="min-w-0 space-y-4" data-testid="edit-group-agent-modal">
      <div className="flex items-center gap-2 pr-8">
        <Bot className="size-4 text-muted-foreground" />
        <h2 className="text-base font-semibold">编辑成员 · {agent.name}</h2>
      </div>

      {error && <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">{error}</p>}

      <div className="space-y-3">
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">名称</label>
          <input
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm outline-none focus:border-foreground/40"
          />
        </div>

        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">职责提示词</label>
          <textarea
            rows={3}
            value={roleDesc}
            onChange={(e) => setRoleDesc(e.target.value)}
            className="w-full rounded-xl border border-border bg-background px-3 py-2 text-xs leading-relaxed outline-none focus:border-foreground/40"
          />
        </div>

        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">模型</label>
          <select
            value={modelId}
            onChange={(e) => setModelId(e.target.value)}
            className="w-full rounded-xl border border-border bg-background px-3 py-2 text-xs outline-none focus:border-foreground/40"
          >
            <option value="default">默认模型</option>
            {models.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.label} ({m.provider})
              </option>
            ))}
          </select>
        </div>

        {allowedSkills.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-xs text-muted-foreground">可用 Skill（留空默认使用内置）</div>
            <div className="flex flex-wrap gap-1.5">
              {allowedSkills.map((sk) => {
                const active = skillIds.includes(sk.skill_id);
                return (
                  <button
                    key={sk.skill_id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleItem(skillIds, sk.skill_id, setSkillIds)}
                    className={`rounded-lg border px-2 py-1 text-[11px] transition-colors ${
                      active
                        ? "border-indigo-500/60 bg-indigo-500/15 text-foreground"
                        : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {sk.name}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {orgConnectors.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-xs text-muted-foreground">组织连接器</div>
            <div className="flex flex-wrap gap-1.5">
              {orgConnectors.map((bundle) => {
                const cid = bundle.installation.installation_id;
                const active = connectorIds.includes(cid);
                return (
                  <button
                    key={cid}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleItem(connectorIds, cid, setConnectorIds)}
                    className={`rounded-lg border px-2 py-1 text-[11px] transition-colors ${
                      active
                        ? "border-indigo-500/60 bg-indigo-500/15 text-foreground"
                        : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {bundle.definition.display_name}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {orgSpaces.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-xs text-muted-foreground">专属组织知识库</div>
            <div className="flex flex-wrap gap-1.5">
              {orgSpaces.map((sp) => {
                const active = spaceIds.includes(sp.space_id);
                return (
                  <button
                    key={sp.space_id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleItem(spaceIds, sp.space_id, setSpaceIds)}
                    className={`rounded-lg border px-2 py-1 text-[11px] transition-colors ${
                      active
                        ? "border-indigo-500/60 bg-indigo-500/15 text-foreground"
                        : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {sp.name}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-4 pt-1 text-xs text-muted-foreground">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
            默认响应者
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
            启用该成员
          </label>
        </div>
      </div>

      <div className="flex justify-end gap-2 pt-1">
        <button
          type="button"
          onClick={dismiss}
          className="rounded-xl px-3.5 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          取消
        </button>
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="inline-flex items-center gap-1 rounded-xl bg-foreground px-4 py-1.5 text-xs font-medium text-background disabled:opacity-40"
        >
          {busy && <Loader2 className="size-3.5 animate-spin" />}
          保存
        </button>
      </div>
    </form>
  );
}
