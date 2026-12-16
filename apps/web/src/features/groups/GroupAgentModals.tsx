"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Check, Loader2, Pencil, Plus, Star, Trash2, X } from "lucide-react";
import React, { useMemo, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { FALLBACK_GROUP_ROLES, FALLBACK_GROUP_TEAMS } from "@/features/groups/presets";
import {
  type AuthSession,
  type CustomTeamMemberSpec,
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
type CustomMode = "role" | "team";

function TeamRolePicker({
  publicRoles,
  customRoles,
  selected,
  defaultRoleId,
  onToggleRole,
  onSetDefault,
}: {
  publicRoles: GroupRolePreset[];
  customRoles: GroupRolePreset[];
  selected: CustomTeamMemberSpec[];
  defaultRoleId: string;
  onToggleRole: (role: CustomTeamMemberSpec) => void;
  onSetDefault: (roleId: string) => void;
}) {
  const selectedKeys = useMemo(
    () => new Set(selected.map((m) => `${m.source}:${m.role_id}`)),
    [selected],
  );

  return (
    <div className="space-y-2.5">
      {/* Selected Roles Chips */}
      <div className="space-y-1">
        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
          <span>已选角色 ({selected.length})</span>
          {selected.length > 0 && <span>点击星标设为默认响应者</span>}
        </div>
        {selected.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border/80 px-3 py-2 text-[11px] text-muted-foreground">
            请从下方选择角色加入团队
          </div>
        ) : (
          <div className="flex flex-wrap gap-1.5" data-testid="custom-team-selected-roles">
            {selected.map((m) => {
              const isDef = defaultRoleId === m.role_id;
              return (
                <span
                  key={`${m.source}:${m.role_id}`}
                  className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 py-0.5 pr-1.5 pl-2 text-[11px] text-foreground"
                >
                  <button
                    type="button"
                    title={isDef ? "默认响应者" : "设为默认响应者"}
                    onClick={() => onSetDefault(m.role_id)}
                    className={`cursor-pointer ${isDef ? "text-amber-500" : "text-muted-foreground/60 hover:text-amber-500"}`}
                  >
                    <Star className={`size-3 ${isDef ? "fill-current" : ""}`} />
                  </button>
                  <span className="font-medium">{m.name}</span>
                  <span className="text-[10px] text-muted-foreground">
                    {m.source === "custom" ? "自建" : "公共"}
                  </span>
                  <button
                    type="button"
                    aria-label={`移除 ${m.name}`}
                    onClick={() => onToggleRole(m)}
                    className="cursor-pointer rounded-full p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <X className="size-3" />
                  </button>
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Role Catalog: Existing Self-built Custom Roles (only when > 0) + Public Roles */}
      <div className="max-h-52 space-y-3 overflow-y-auto rounded-xl border border-border/75 bg-muted/20 p-2.5">
        {customRoles.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-foreground">自建角色 ({customRoles.length})</div>
            <div className="grid grid-cols-2 gap-1.5">
              {customRoles.map((r) => {
                const active = selectedKeys.has(`custom:${r.role_id}`);
                return (
                  <button
                    key={r.role_id}
                    type="button"
                    data-testid={`pick-custom-role-${r.role_id}`}
                    aria-pressed={active}
                    onClick={() =>
                      onToggleRole({
                        source: "custom",
                        role_id: r.role_id,
                        name: r.name,
                        role_description: r.role_description,
                        model_id: r.model_id ?? "default",
                      })
                    }
                    className={`flex cursor-pointer items-center justify-between gap-1.5 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
                      active
                        ? "border-indigo-500/60 bg-indigo-500/12 text-foreground"
                        : "border-border/75 bg-background text-foreground/85 hover:bg-muted/60"
                    }`}
                  >
                    <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                    {active ? <Check className="size-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" /> : <Plus className="size-3 shrink-0 text-muted-foreground" />}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <div className={`space-y-1.5 ${customRoles.length > 0 ? "border-t border-border/60 pt-2" : ""}`}>
          <div className="text-[11px] font-medium text-foreground">公共角色 ({publicRoles.length})</div>
          <div className="grid grid-cols-2 gap-1.5">
            {publicRoles.map((r) => {
              const active = selectedKeys.has(`public:${r.role_id}`);
              return (
                <button
                  key={r.role_id}
                  type="button"
                  data-testid={`pick-public-role-${r.role_id}`}
                  aria-pressed={active}
                  onClick={() =>
                    onToggleRole({
                      source: "public",
                      role_id: r.role_id,
                      name: r.name,
                      role_description: r.role_description,
                    })
                  }
                  className={`flex cursor-pointer items-center justify-between gap-1.5 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
                    active
                      ? "border-indigo-500/60 bg-indigo-500/12 text-foreground"
                      : "border-border/75 bg-background text-foreground/85 hover:bg-muted/60"
                  }`}
                >
                  <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                  {active ? <Check className="size-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" /> : <Plus className="size-3 shrink-0 text-muted-foreground" />}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}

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
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<AddTab>("team");
  const [customMode, setCustomMode] = useState<CustomMode>("role");

  // Custom role creation form
  const [customName, setCustomName] = useState("");
  const [customRole, setCustomRole] = useState("");
  const [saveCustomRoleToLibrary, setSaveCustomRoleToLibrary] = useState(true);

  // Custom team creation form
  const [teamName, setTeamName] = useState("");
  const [teamGoal, setTeamGoal] = useState("");
  const [teamMembers, setTeamMembers] = useState<CustomTeamMemberSpec[]>([]);
  const [teamDefaultRoleId, setTeamDefaultRoleId] = useState("");

  // Manage self-built teams edit state
  const [editingTeamId, setEditingTeamId] = useState<string | null>(null);
  const [editTeamName, setEditTeamName] = useState("");
  const [editTeamGoal, setEditTeamGoal] = useState("");
  const [editTeamMembers, setEditTeamMembers] = useState<CustomTeamMemberSpec[]>([]);
  const [editTeamDefaultRoleId, setEditTeamDefaultRoleId] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addedNames, setAddedNames] = useState<Set<string>>(
    () => new Set(existingAgents.map((a) => a.name.trim().toLowerCase())),
  );

  const presetsQueryKey = ["group-presets", session.tenantId, session.principalId];
  const { data: presets, refetch: refetchPresets } = useQuery({
    queryKey: presetsQueryKey,
    queryFn: () => groupsApi(session).presets(),
    staleTime: 60_000,
  });

  const publicRoles = presets?.roles ?? FALLBACK_GROUP_ROLES;
  const publicTeams = presets?.teams ?? FALLBACK_GROUP_TEAMS;
  const customRoles = presets?.custom_roles ?? [];
  const customTeams = presets?.custom_teams ?? [];

  const allTeams = useMemo(() => [...customTeams, ...publicTeams], [customTeams, publicTeams]);
  const allRoles = useMemo(() => [...customRoles, ...publicRoles], [customRoles, publicRoles]);

  const refreshPresets = async () => {
    await queryClient.invalidateQueries({ queryKey: ["group-presets", session.tenantId] });
    await refetchPresets();
  };

  const toggleMemberInList = (
    role: CustomTeamMemberSpec,
    list: CustomTeamMemberSpec[],
    setList: React.Dispatch<React.SetStateAction<CustomTeamMemberSpec[]>>,
    currentDefault: string,
    setDefault: React.Dispatch<React.SetStateAction<string>>,
  ) => {
    const exists = list.some((m) => m.source === role.source && m.role_id === role.role_id);
    if (exists) {
      const next = list.filter((m) => !(m.source === role.source && m.role_id === role.role_id));
      setList(next);
      if (currentDefault === role.role_id) {
        setDefault(next[0]?.role_id ?? "");
      }
    } else {
      const next = [...list, role];
      setList(next);
      if (!currentDefault) setDefault(role.role_id);
    }
  };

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
        model_id: role.model_id ?? "default",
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

  const handleAddCustomRole = async (e: React.FormEvent) => {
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
      if (saveCustomRoleToLibrary) {
        await groupsApi(session).createCustomRole({
          name: clean,
          role_description: customRole.trim(),
        });
        await refreshPresets();
      }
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

  const handleCreateCustomTeam = async (applyImmediately: boolean) => {
    const clean = teamName.trim();
    if (!clean || teamMembers.length === 0 || busy) return;
    setBusy(true);
    setError(null);
    try {
      const created = await groupsApi(session).createCustomTeam({
        name: clean,
        goal: teamGoal.trim(),
        member_roles: teamMembers,
        default_role_id: teamDefaultRoleId || teamMembers[0]?.role_id || "",
      });
      await refreshPresets();
      setTeamName("");
      setTeamGoal("");
      setTeamMembers([]);
      setTeamDefaultRoleId("");
      if (applyImmediately) {
        await groupsApi(session).applyTeamPreset(groupId, created.team_id);
        resolve(true);
      } else {
        setTab("team");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建团队失败");
    } finally {
      setBusy(false);
    }
  };

  const startEditTeam = (team: GroupTeamPreset) => {
    const members: CustomTeamMemberSpec[] =
      team.member_roles && team.member_roles.length > 0
        ? team.member_roles
        : team.role_ids.map((rid, idx) => ({
            source: "public",
            role_id: rid,
            name: team.role_names[idx] ?? rid,
          }));
    setEditingTeamId(team.team_id);
    setEditTeamName(team.name);
    setEditTeamGoal(team.goal ?? "");
    setEditTeamMembers(members);
    setEditTeamDefaultRoleId(team.default_role_id || members[0]?.role_id || "");
    setError(null);
  };

  const handleSaveEditTeam = async () => {
    if (!editingTeamId || !editTeamName.trim() || editTeamMembers.length === 0 || busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).updateCustomTeam(editingTeamId, {
        name: editTeamName.trim(),
        goal: editTeamGoal.trim(),
        member_roles: editTeamMembers,
        default_role_id: editTeamDefaultRoleId || editTeamMembers[0]?.role_id || "",
      });
      await refreshPresets();
      setEditingTeamId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存团队失败");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCustomTeam = async (teamId: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).deleteCustomTeam(teamId);
      if (editingTeamId === teamId) setEditingTeamId(null);
      await refreshPresets();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除团队失败");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCustomRole = async (roleId: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).deleteCustomRole(roleId);
      await refreshPresets();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除角色失败");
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
            data-testid={`add-member-tab-${item.id}`}
            aria-selected={tab === item.id}
            onClick={() => {
              setTab(item.id);
              setError(null);
            }}
            className={`cursor-pointer rounded-lg py-1.5 transition-colors ${
              tab === item.id
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </p>
      )}

      {/* Tab 1: Teams (Custom with inline management + Built-in) */}
      {tab === "team" && (
        <div role="tabpanel" data-testid="group-teams-panel" className="max-h-80 space-y-2 overflow-y-auto pr-0.5">
          {allTeams.map((team) => {
            const isCustom = team.source === "custom";
            const isEditing = isCustom && editingTeamId === team.team_id;
            const allPresent =
              team.role_names.length > 0 &&
              team.role_names.every((n) => addedNames.has(n.toLowerCase()));
            if (isEditing) {
              return (
                <div
                  key={team.team_id}
                  data-testid={`custom-team-card-${team.team_id}`}
                  className="space-y-2.5 rounded-xl border border-border/80 bg-background/80 p-3"
                >
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <input
                      type="text"
                      aria-label="编辑团队名称"
                      data-testid="edit-custom-team-name"
                      value={editTeamName}
                      onChange={(e) => setEditTeamName(e.target.value)}
                      className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground/40"
                    />
                    <input
                      type="text"
                      aria-label="编辑团队目标"
                      value={editTeamGoal}
                      onChange={(e) => setEditTeamGoal(e.target.value)}
                      placeholder="团队目标（可选）"
                      className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground/40"
                    />
                  </div>
                  <TeamRolePicker
                    publicRoles={publicRoles}
                    customRoles={customRoles}
                    selected={editTeamMembers}
                    defaultRoleId={editTeamDefaultRoleId}
                    onToggleRole={(role) =>
                      toggleMemberInList(
                        role,
                        editTeamMembers,
                        setEditTeamMembers,
                        editTeamDefaultRoleId,
                        setEditTeamDefaultRoleId,
                      )
                    }
                    onSetDefault={setEditTeamDefaultRoleId}
                  />
                  <div className="flex justify-end gap-1.5">
                    <button
                      type="button"
                      onClick={() => setEditingTeamId(null)}
                      className="cursor-pointer rounded-lg px-2.5 py-1 text-xs text-muted-foreground hover:bg-muted"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      data-testid="save-edit-custom-team-btn"
                      disabled={busy || !editTeamName.trim() || editTeamMembers.length === 0}
                      onClick={() => void handleSaveEditTeam()}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-foreground px-3 py-1 text-xs font-medium text-background disabled:opacity-45"
                    >
                      {busy && <Loader2 className="size-3 animate-spin" />}
                      保存修改
                    </button>
                  </div>
                </div>
              );
            }
            return (
              <div
                key={team.team_id}
                data-testid={isCustom ? `custom-team-card-${team.team_id}` : `public-team-card-${team.team_id}`}
                className="flex items-center justify-between gap-2 rounded-xl border border-border/80 bg-background/60 px-3.5 py-2.5 transition-colors hover:bg-muted/60"
              >
                <button
                  type="button"
                  disabled={busy || allPresent}
                  onClick={() => void handleApplyTeam(team)}
                  className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-3 text-left disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium text-foreground">{team.name}</span>
                      {isCustom && (
                        <span className="shrink-0 rounded-md bg-indigo-500/12 px-1.5 py-0.25 text-[10px] font-medium text-indigo-600 dark:text-indigo-400">
                          自建
                        </span>
                      )}
                      <span className="truncate text-[11px] text-muted-foreground">
                        {team.role_names.join(" · ")}
                      </span>
                    </div>
                    {team.goal && (
                      <p className="mt-0.5 truncate text-[11px] text-muted-foreground/80">{team.goal}</p>
                    )}
                  </div>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {allPresent ? (
                      <Check className="size-4" />
                    ) : busy ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <Plus className="size-4" />
                    )}
                  </span>
                </button>
                {isCustom && (
                  <div className="flex shrink-0 items-center gap-0.5 border-l border-border/60 pl-1.5">
                    <button
                      type="button"
                      aria-label={`编辑团队 ${team.name}`}
                      data-testid={`edit-custom-team-${team.team_id}`}
                      disabled={busy}
                      onClick={() => startEditTeam(team)}
                      className="cursor-pointer rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-45"
                    >
                      <Pencil className="size-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label={`删除团队 ${team.name}`}
                      data-testid={`delete-custom-team-${team.team_id}`}
                      disabled={busy}
                      onClick={() => void handleDeleteCustomTeam(team.team_id)}
                      className="cursor-pointer rounded-lg p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-45"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Tab 2: Roles (Custom with delete + Public) */}
      {tab === "role" && (
        <div role="tabpanel" className="grid max-h-80 grid-cols-1 gap-1.5 overflow-y-auto pr-0.5 sm:grid-cols-2">
          {allRoles.map((role) => {
            const added = addedNames.has(role.name.toLowerCase());
            const isCustom = role.source === "custom";
            return (
              <div
                key={`${role.source ?? "public"}:${role.role_id}`}
                className="flex items-start justify-between gap-1.5 rounded-xl border border-border/80 bg-background/60 px-3 py-2.5 transition-colors hover:bg-muted/60"
              >
                <button
                  type="button"
                  disabled={busy || added}
                  onClick={() => void handleAddRole(role)}
                  className="flex min-w-0 flex-1 cursor-pointer items-start justify-between gap-2 text-left disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-xs font-medium text-foreground">{role.name}</span>
                      {isCustom && (
                        <span className="shrink-0 rounded bg-indigo-500/12 px-1 py-0.25 text-[9.5px] font-medium text-indigo-600 dark:text-indigo-400">
                          自建
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">
                      {role.role_description || "自定义职责角色"}
                    </p>
                  </div>
                  <span className="mt-0.5 shrink-0 text-muted-foreground">
                    {added ? <Check className="size-3.5" /> : <Plus className="size-3.5" />}
                  </span>
                </button>
                {isCustom && (
                  <button
                    type="button"
                    aria-label={`删除自建角色 ${role.name}`}
                    data-testid={`delete-custom-role-${role.role_id}`}
                    disabled={busy}
                    onClick={() => void handleDeleteCustomRole(role.role_id)}
                    className="mt-0.5 shrink-0 cursor-pointer rounded-md p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-45"
                  >
                    <Trash2 className="size-3" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Tab 3: Custom — Switch between Create Role & Create Team */}
      {tab === "custom" && (
        <div role="tabpanel" className="space-y-3">
          <div
            role="radiogroup"
            aria-label="自定义创建类型"
            className="inline-flex rounded-full border border-border/75 bg-muted/50 p-0.5 text-xs font-medium"
          >
            <button
              type="button"
              role="radio"
              aria-checked={customMode === "role"}
              data-testid="custom-mode-role"
              onClick={() => {
                setCustomMode("role");
                setError(null);
              }}
              className={`cursor-pointer rounded-full px-3.5 py-1 transition-colors ${
                customMode === "role"
                  ? "bg-foreground text-background shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              创建角色
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={customMode === "team"}
              data-testid="custom-mode-team"
              onClick={() => {
                setCustomMode("team");
                setError(null);
              }}
              className={`cursor-pointer rounded-full px-3.5 py-1 transition-colors ${
                customMode === "team"
                  ? "bg-foreground text-background shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              创建团队
            </button>
          </div>

          {customMode === "role" ? (
            <form onSubmit={(e) => void handleAddCustomRole(e)} className="space-y-3">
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
              <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={saveCustomRoleToLibrary}
                  onChange={(e) => setSaveCustomRoleToLibrary(e.target.checked)}
                />
                同时保存到自建角色库（可在创建团队时复用）
              </label>
              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={dismiss}
                  className="cursor-pointer rounded-xl px-3 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={busy || !customName.trim()}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-xl bg-foreground px-3.5 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  添加
                </button>
              </div>
            </form>
          ) : (
            <div className="space-y-3" data-testid="create-custom-team-form">
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <div className="space-y-1">
                  <label className="text-xs text-muted-foreground">团队名称</label>
                  <input
                    type="text"
                    autoFocus
                    aria-label="团队名称"
                    data-testid="custom-team-name-input"
                    value={teamName}
                    onChange={(e) => setTeamName(e.target.value)}
                    placeholder="例如：财报合规专班"
                    className="w-full rounded-xl border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground/40"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs text-muted-foreground">团队目标（可选）</label>
                  <input
                    type="text"
                    aria-label="团队目标"
                    data-testid="custom-team-goal-input"
                    value={teamGoal}
                    onChange={(e) => setTeamGoal(e.target.value)}
                    placeholder="例如：输出经过审查的合规结论"
                    className="w-full rounded-xl border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground/40"
                  />
                </div>
              </div>

              <TeamRolePicker
                publicRoles={publicRoles}
                customRoles={customRoles}
                selected={teamMembers}
                defaultRoleId={teamDefaultRoleId}
                onToggleRole={(role) =>
                  toggleMemberInList(role, teamMembers, setTeamMembers, teamDefaultRoleId, setTeamDefaultRoleId)
                }
                onSetDefault={setTeamDefaultRoleId}
              />

              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  data-testid="save-custom-team-only-btn"
                  disabled={busy || !teamName.trim() || teamMembers.length === 0}
                  onClick={() => void handleCreateCustomTeam(false)}
                  className="cursor-pointer rounded-xl border border-border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted disabled:opacity-40"
                >
                  仅保存团队
                </button>
                <button
                  type="button"
                  data-testid="save-and-apply-custom-team-btn"
                  disabled={busy || !teamName.trim() || teamMembers.length === 0}
                  onClick={() => void handleCreateCustomTeam(true)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-xl bg-foreground px-3.5 py-1.5 text-xs font-medium text-background disabled:opacity-40"
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  保存并加入群聊
                </button>
              </div>
            </div>
          )}
        </div>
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
