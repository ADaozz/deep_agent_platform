"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, BookOpen, Bot, Plus, ShieldCheck, Trash2, UserPlus, Users, X } from "lucide-react";
import React, { useState } from "react";

import {
  type AuthSession,
  fetchTenantMembers,
  groupsApi,
  knowledgeApi,
} from "@/lib/api";

export function GroupDrawer({
  session,
  groupId,
  onClose,
  onGroupArchived,
}: {
  session: AuthSession;
  groupId: string;
  onClose: () => void;
  onGroupArchived: () => void;
}) {
  const queryClient = useQueryClient();
  const [agentName, setAgentName] = useState("");
  const [agentRole, setAgentRole] = useState("");
  const [agentDefault, setAgentDefault] = useState(false);
  const [invitePid, setInvitePid] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: detail, refetch } = useQuery({
    queryKey: ["group-detail", session.tenantId, groupId],
    queryFn: () => groupsApi(session).detail(groupId),
  });

  const { data: tenantMembers = [] } = useQuery({
    queryKey: ["tenant-members", session.tenantId],
    queryFn: () => fetchTenantMembers(session),
  });

  const { data: spaces = [] } = useQuery({
    queryKey: ["knowledge-spaces", session.tenantId],
    queryFn: () => knowledgeApi(session).spaces(),
  });

  const group = detail?.group;
  const members = detail?.members ?? [];
  const agents = detail?.agents ?? [];
  const orgSpaces = spaces.filter((s) => s.visibility === "tenant");
  const memberIds = new Set(members.map((m) => m.principal_id));
  const invitableMembers = tenantMembers.filter((m) => !memberIds.has(m.principal_id));

  const sync = async () => {
    await refetch();
    void queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId] });
  };

  const handleAddAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!agentName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).addAgent(groupId, {
        name: agentName.trim(),
        role_description: agentRole.trim(),
        is_default: agentDefault || agents.length === 0,
      });
      setAgentName("");
      setAgentRole("");
      setAgentDefault(false);
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加 Agent 失败");
    } finally {
      setBusy(false);
    }
  };

  const handleInvite = async () => {
    if (!invitePid) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).inviteMember(groupId, invitePid);
      setInvitePid("");
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "邀请成员失败");
    } finally {
      setBusy(false);
    }
  };

  const toggleSpace = async (spaceId: string) => {
    if (!group) return;
    const current = new Set(group.knowledge_space_ids);
    if (current.has(spaceId)) current.delete(spaceId);
    else current.add(spaceId);
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).update(groupId, { knowledge_space_ids: Array.from(current) });
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新群组知识库失败");
    } finally {
      setBusy(false);
    }
  };

  const handleArchive = async () => {
    setBusy(true);
    try {
      await groupsApi(session).update(groupId, { archived: true });
      void queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId] });
      onGroupArchived();
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      data-testid="group-drawer"
      aria-label="群组配置与成员"
      className="flex h-full w-full shrink-0 flex-col border-l border-border bg-background sm:w-[400px]"
    >
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold">群组配置 · {group?.name}</h2>
        <button
          type="button"
          aria-label="关闭群组配置"
          onClick={onClose}
          className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto p-4 text-xs">
        {error && <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-destructive">{error}</p>}

        {/* Privacy boundary note */}
        <div className="flex items-start gap-2 rounded-xl border border-border bg-muted/40 p-3 text-[11px] text-muted-foreground">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
          <span>群组 Agent 仅访问本群对话与下方显式授权的组织共享资料，绝不读取任何成员的个人记忆、私有文件或个人凭证。</span>
        </div>

        {/* Persistent Agent Members */}
        <section className="space-y-2.5">
          <div className="flex items-center gap-1.5 font-medium text-foreground">
            <Bot className="size-3.5 text-indigo-600 dark:text-indigo-400" />
            持久化 Agent 成员 ({agents.length})
          </div>
          <div className="space-y-1.5">
            {agents.map((a) => (
              <div key={a.agent_id} className="flex items-center justify-between rounded-xl border border-border px-3 py-2">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate font-medium text-foreground">{a.name}</span>
                    {a.is_default && (
                      <span className="rounded bg-indigo-500/10 px-1.5 py-0.5 text-[10px] text-indigo-600 dark:text-indigo-400">
                        默认响应
                      </span>
                    )}
                  </div>
                  {a.role_description && (
                    <p className="truncate text-[11px] text-muted-foreground">{a.role_description}</p>
                  )}
                </div>
                <button
                  type="button"
                  aria-label={`移除 Agent ${a.name}`}
                  onClick={() => void groupsApi(session).removeAgent(groupId, a.agent_id).then(sync)}
                  className="rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
          <form onSubmit={(e) => void handleAddAgent(e)} className="space-y-2 rounded-xl border border-border p-3">
            <input
              type="text"
              value={agentName}
              onChange={(e) => setAgentName(e.target.value)}
              placeholder="Agent 名称（如：架构师、测试官）"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={agentRole}
              onChange={(e) => setAgentRole(e.target.value)}
              placeholder="简短职责描述"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs"
            />
            <div className="flex items-center justify-between">
              <label className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <input
                  type="checkbox"
                  checked={agentDefault}
                  onChange={(e) => setAgentDefault(e.target.checked)}
                />
                未 @ 任何人时默认由其响应
              </label>
              <button
                type="submit"
                disabled={busy || !agentName.trim()}
                className="inline-flex items-center gap-1 rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-neutral-800 disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
              >
                <Plus className="size-3" /> 添加 Agent
              </button>
            </div>
          </form>
        </section>

        {/* Human Members */}
        <section className="space-y-2.5">
          <div className="flex items-center gap-1.5 font-medium text-foreground">
            <Users className="size-3.5" />
            组织成员 ({members.length})
          </div>
          <div className="space-y-1.5">
            {members.map((m) => (
              <div key={m.principal_id} className="flex items-center justify-between rounded-xl border border-border px-3 py-2">
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium text-foreground">{m.display_name || m.email}</div>
                  <div className="truncate text-[11px] text-muted-foreground">{m.email}</div>
                </div>
                {m.principal_id !== session.principalId && (
                  <button
                    type="button"
                    aria-label={`移出成员 ${m.display_name || m.email}`}
                    onClick={() => void groupsApi(session).removeMember(groupId, m.principal_id).then(sync)}
                    className="rounded-lg p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
          {invitableMembers.length > 0 && (
            <div className="flex items-center gap-2">
              <select
                value={invitePid}
                onChange={(e) => setInvitePid(e.target.value)}
                className="flex-1 rounded-lg border border-border bg-background px-2 py-1.5 text-xs"
              >
                <option value="">选择组织成员邀请加入…</option>
                {invitableMembers.map((m) => (
                  <option key={m.principal_id} value={m.principal_id}>
                    {m.display_name || m.email || m.principal_id}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busy || !invitePid}
                onClick={() => void handleInvite()}
                className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs hover:bg-muted disabled:opacity-40"
              >
                <UserPlus className="size-3.5" /> 邀请
              </button>
            </div>
          )}
        </section>

        {/* Organization Shared Knowledge Spaces */}
        <section className="space-y-2">
          <div className="flex items-center gap-1.5 font-medium text-foreground">
            <BookOpen className="size-3.5" />
            授权的组织共享知识库
          </div>
          {orgSpaces.length === 0 ? (
            <p className="text-[11px] text-muted-foreground">当前组织暂无共享知识库（仅组织共享知识库可授权给群组）。</p>
          ) : (
            <div className="space-y-1">
              {orgSpaces.map((sp) => {
                const checked = group?.knowledge_space_ids.includes(sp.space_id) ?? false;
                return (
                  <label
                    key={sp.space_id}
                    className="flex cursor-pointer items-center justify-between rounded-xl border border-border px-3 py-2 hover:bg-muted/40"
                  >
                    <span className="truncate text-foreground">{sp.name}</span>
                    <input type="checkbox" checked={checked} onChange={() => void toggleSpace(sp.space_id)} />
                  </label>
                );
              })}
            </div>
          )}
        </section>

        {/* Archive */}
        <div className="border-t border-border pt-4">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleArchive()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-destructive/40 px-3 py-1.5 text-xs text-destructive hover:bg-destructive/10"
          >
            <Archive className="size-3.5" /> 归档群组
          </button>
        </div>
      </div>
    </aside>
  );
}
