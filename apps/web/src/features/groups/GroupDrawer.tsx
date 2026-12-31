"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ArrowUpRight,
  BookOpen,
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Ellipsis,
  Link2,
  MessageSquarePlus,
  Pencil,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  Star,
  Trash2,
  UserPlus, X
} from "lucide-react";
import React, { useEffect, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { UserAvatar } from "@/components/ui/user-avatar";
import { buildAgentToneMap, getAgentAvatarTone } from "@/features/groups/agentAvatar";
import { AddGroupAgentModal, EditGroupAgentModal } from "@/features/groups/GroupAgentModals";
import {
  type AuthSession,
  type GroupAgentItem,
  type ManagedSessionItem,
  fetchTenantMembers,
  groupsApi,
  knowledgeApi,
} from "@/lib/api";

import { useDismiss } from "@/components/ui/useDismiss";
import { groupKeys, useGroupDetail } from "./groupFeed";
import { newGroupSubmissionKey } from "./groupSubmission";

interface GroupDrawerProps {
  session: AuthSession;
  groupId: string;
  onClose: () => void;
  onGroupArchived: () => void;
  onOpenManagedSession?: (conversationId: string, branchId?: string) => void;
}

export function GroupDrawer(props: GroupDrawerProps) {
  const scope = groupKeys(props.session, props.groupId).sessions;
  return <GroupDrawerContent key={JSON.stringify(scope)} {...props} />;
}

function GroupDrawerContent({
  session,
  groupId,
  onClose,
  onGroupArchived,
  onOpenManagedSession,
}: GroupDrawerProps) {
  const modal = useModalHost();
  const queryClient = useQueryClient();

  const [headerMenuOpen, setHeaderMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState("");
  const [agentMenuId, setAgentMenuId] = useState<string | null>(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [invitePid, setInvitePid] = useState("");
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [privacyExpanded, setPrivacyExpanded] = useState(false);

  const [descDraft, setDescDraft] = useState("");
  const [roundsDraft, setRoundsDraft] = useState(4);
  const [depthDraft, setDepthDraft] = useState(2);

  const [busy, setBusy] = useState(false);
  const [inviteCopying, setInviteCopying] = useState(false);
  const [inviteCopied, setInviteCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [creatingSessionAgentId, setCreatingSessionAgentId] = useState<string | null>(null);
  const [sessionTitleDraft, setSessionTitleDraft] = useState("");
  const [sessionPromptDraft, setSessionPromptDraft] = useState("");
  const creation = React.useRef<{ key: string; pending: boolean } | null>(null);
  React.useLayoutEffect(() => () => { creation.current = null; }, []);

  const { data: detail, refetch } = useGroupDetail(session, groupId);
  const { data: managedSessions = [], refetch: refetchManagedSessions } = useQuery<ManagedSessionItem[]>({
    queryKey: groupKeys(session, groupId).sessions,
    queryFn: () => groupsApi(session).sessions(groupId),
  });
  const sessionsByAgent = React.useMemo(() => {
    const map = new Map<string, ManagedSessionItem[]>();
    for (const s of managedSessions) {
      if (!s.manager_agent_id) continue;
      const list = map.get(s.manager_agent_id) ?? [];
      list.push(s);
      map.set(s.manager_agent_id, list);
    }
    return map;
  }, [managedSessions]);

  const resetSessionForm = (agentId: string | null) => {
    creation.current = null;
    setCreatingSessionAgentId(agentId);
    setSessionTitleDraft("");
    setSessionPromptDraft("");
  };

  const handleCreateManagedSession = async (e: React.FormEvent, agentId: string) => {
    e.preventDefault();
    const title = sessionTitleDraft.trim();
    if (!title || busy || creation.current?.pending) return;
    const attempt = creation.current ?? { key: newGroupSubmissionKey(), pending: false };
    creation.current = attempt;
    attempt.pending = true;
    setBusy(true);
    setError(null);
    try {
      const created = await groupsApi(session).createManagedSession(groupId, agentId, {
        idempotency_key: attempt.key,
        title,
        initial_instruction: sessionPromptDraft.trim(),
      });
      await Promise.all([
        refetchManagedSessions(),
        queryClient.invalidateQueries({
          queryKey: ["conversations", session.tenantId, session.principalId, session.workspaceId],
        }),
      ]);
      if (creation.current !== attempt) return;
      resetSessionForm(null);
      onClose();
      onOpenManagedSession?.(created.conversation_id, created.branch_id);
    } catch (err) {
      if (creation.current === attempt) setError(err instanceof Error ? err.message : "创建托管会话失败");
    } finally {
      attempt.pending = false;
      setBusy(false);
    }
  };
  const { data: tenantMembers = [] } = useQuery({
    queryKey: ["tenant-members", session.tenantId, session.principalId],
    queryFn: () => fetchTenantMembers(session),
  });

  const { data: spaces = [] } = useQuery({
    queryKey: ["knowledge-spaces", session.tenantId, session.principalId],
    queryFn: () => knowledgeApi(session).spaces(),
  });

  const group = detail?.group;
  const members = detail?.members ?? [];
  const agents = detail?.agents ?? [];
  const agentToneMap = React.useMemo(() => buildAgentToneMap(agents), [agents]);
  const orgSpaces = spaces.filter((s) => s.visibility === "tenant");
  const authorizedCount = group
    ? group.knowledge_space_ids.filter((id) => orgSpaces.some((s) => s.space_id === id)).length
    : 0;
  const memberIds = new Set(members.map((m) => m.principal_id));
  const invitableMembers = tenantMembers.filter((m) => !memberIds.has(m.principal_id));
  const isCreator = Boolean(group && group.created_by === session.principalId);
  const myMemberRole = members.find((m) => m.principal_id === session.principalId)?.role;
  const canCreateInvite =
    isCreator ||
    myMemberRole === "owner" ||
    myMemberRole === "admin" ||
    session.role === "org_owner" ||
    session.role === "org_admin";

  useEffect(() => {
    if (!group) return;
    setDescDraft(group.description ?? "");
    setRoundsDraft(group.max_collab_rounds ?? 4);
    setDepthDraft(group.max_delegation_depth ?? 2);
  }, [group]);

  useDismiss(headerMenuOpen || !!agentMenuId, "[data-drawer-menu]", () => {
    setHeaderMenuOpen(false);
    setAgentMenuId(null);
  });

  const sync = async () => {
    await refetch();
    void queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId, session.principalId] });
  };

  const handleOpenAddAgent = async () => {
    const changed = await modal.open(AddGroupAgentModal, {
      session,
      groupId,
      existingAgents: agents,
    });
    if (changed) await sync();
  };

  const handleOpenEditAgent = async (agent: GroupAgentItem) => {
    setAgentMenuId(null);
    const changed = await modal.open(EditGroupAgentModal, {
      session,
      groupId,
      agent,
    });
    if (changed) await sync();
  };

  const handleSetDefaultAgent = async (agent: GroupAgentItem) => {
    setAgentMenuId(null);
    if (busy || agent.is_default) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).updateAgent(groupId, agent.agent_id, { is_default: true });
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换默认响应者失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveAgent = async (agent: GroupAgentItem) => {
    setAgentMenuId(null);
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).removeAgent(groupId, agent.agent_id);
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "移除成员失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = renameDraft.trim();
    if (!clean || busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).update(groupId, { name: clean });
      setRenaming(false);
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "重命名失败");
    } finally {
      setBusy(false);
    }
  };

  const handleInvite = async () => {
    if (!invitePid || busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).inviteMember(groupId, invitePid);
      setInvitePid("");
      setInviteOpen(false);
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "邀请成员失败");
    } finally {
      setBusy(false);
    }
  };

  const toggleSpace = async (spaceId: string) => {
    if (!group || busy) return;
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

  const handleSaveAdvanced = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).update(groupId, {
        description: descDraft.trim(),
        max_collab_rounds: roundsDraft,
        max_delegation_depth: depthDraft,
      });
      await sync();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存高级设置失败");
    } finally {
      setBusy(false);
    }
  };

  const handleArchive = async () => {
    setHeaderMenuOpen(false);
    setBusy(true);
    try {
      await groupsApi(session).update(groupId, { archived: true });
      void queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId, session.principalId] });
      void queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId] });
      onGroupArchived();
      onClose();
    } finally {
      setBusy(false);
    }
  };

  const handleDissolve = async () => {
    setHeaderMenuOpen(false);
    if (!isCreator || busy) return;
    const confirmed = await modal.confirm({
      title: "解散群聊",
      description: `确认解散「${group?.name ?? "当前群聊"}」？解散后所有成员将被移出，群聊不可恢复。`,
      action: "确认解散",
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(true);
    setError(null);
    try {
      await groupsApi(session).dissolve(groupId);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId] }),
      ]);
      onGroupArchived();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "解散群聊失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCopyInviteLink = async () => {
    if (inviteCopying) return;
    setInviteCopying(true);
    setError(null);
    try {
      const inv = await groupsApi(session).createInvite(groupId);
      const url = `${window.location.origin}/groups/join/${inv.token}`;
      let copied = false;
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(url);
          copied = true;
        } catch {
          copied = false;
        }
      }
      if (!copied && typeof document !== "undefined") {
        const ta = document.createElement("textarea");
        ta.value = url;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setInviteCopied(true);
      window.setTimeout(() => setInviteCopied(false), 2400);
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成邀请链接失败");
    } finally {
      setInviteCopying(false);
    }
  };

  return (
    <aside
      data-testid="group-drawer"
      aria-label="群组配置与成员"
      className="fixed inset-y-0 right-0 z-40 flex h-full w-[min(340px,100vw)] shrink-0 flex-col border-l border-border bg-background shadow-xl lg:static lg:z-auto lg:w-[340px] lg:shadow-none"
    >
      {/* Minimal Header with Top More Menu */}
      <div className="flex items-center justify-between gap-2 border-b border-border/70 px-4 py-3">
        {renaming ? (
          <form onSubmit={(e) => void handleRenameSubmit(e)} className="flex min-w-0 flex-1 items-center gap-1.5">
            <input
              type="text"
              autoFocus
              value={renameDraft}
              onChange={(e) => setRenameDraft(e.target.value)}
              className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:border-foreground/40"
            />
            <button
              type="submit"
              disabled={busy || !renameDraft.trim()}
              aria-label="保存群组名称"
              className="rounded-lg p-1 text-foreground hover:bg-muted disabled:opacity-40"
            >
              <Check className="size-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setRenaming(false)}
              aria-label="取消重命名"
              className="rounded-lg p-1 text-muted-foreground hover:bg-muted"
            >
              <X className="size-3.5" />
            </button>
          </form>
        ) : (
          <h2 className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground">
            {group?.name ?? "群组"}
          </h2>
        )}

        <div className="flex shrink-0 items-center gap-0.5">
          <div className="relative" data-drawer-menu>
            <button
              type="button"
              aria-label="群组更多操作"
              aria-haspopup="menu"
              aria-expanded={headerMenuOpen}
              onClick={() => setHeaderMenuOpen((prev) => !prev)}
              className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <Ellipsis className="size-4" />
            </button>
            {headerMenuOpen && (
              <div
                role="menu"
                className="absolute right-0 top-full z-30 mt-1 min-w-32 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setHeaderMenuOpen(false);
                    setRenameDraft(group?.name ?? "");
                    setRenaming(true);
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                >
                  <Pencil className="size-3.5 text-muted-foreground" />
                  重命名群组
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => void handleArchive()}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-destructive hover:bg-destructive/10"
                >
                  <Archive className="size-3.5" />
                  归档群组
                </button>
                {isCreator && (
                  <button
                    type="button"
                    role="menuitem"
                    data-testid="drawer-dissolve-group-btn"
                    onClick={() => void handleDissolve()}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-destructive hover:bg-destructive/10"
                  >
                    <Trash2 className="size-3.5" />
                    解散群聊
                  </button>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            aria-label="关闭群组配置"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      {/* Progressive Disclosure Body */}
      <div className="flex-1 space-y-5 overflow-y-auto px-3 py-4 text-xs">
        {error && <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-destructive">{error}</p>}

        {/* 1. Agent Members (Compact List + Unified Add Trigger) */}
        <section className="space-y-1.5">
          <div className="flex items-center justify-between px-1.5">
            <span className="text-[11px] font-medium text-muted-foreground">
              Agent 成员 ({agents.length})
            </span>
            <button
              type="button"
              onClick={() => void handleOpenAddAgent()}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-muted"
            >
              <Plus className="size-3.5" />
              添加成员
            </button>
          </div>

          {agents.length === 0 ? (
            <button
              type="button"
              onClick={() => void handleOpenAddAgent()}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-border py-4 text-xs text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground"
            >
              <Plus className="size-3.5" />
              添加团队或角色成员
            </button>
          ) : (
            <div className="space-y-0.5">
              {agents.map((a) => {
                const roleSessions = sessionsByAgent.get(a.agent_id) ?? [];
                return (
                <div key={a.agent_id} className="space-y-1">
                <div
                  data-testid={`drawer-agent-${a.agent_id}`}
                  className="group/row relative flex items-center gap-2.5 rounded-xl px-2 py-2 transition-colors hover:bg-muted/50"
                >
                  <span
                    className={`flex size-7 shrink-0 items-center justify-center rounded-full ${getAgentAvatarTone(a.agent_id, agentToneMap).avatarClass}`}
                  >
                    <Bot className="size-3.5" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className={`truncate font-medium ${a.enabled ? "text-foreground" : "text-muted-foreground line-through"}`}>
                        {a.name}
                      </span>
                      {a.is_default && (
                        <span className="shrink-0 rounded bg-indigo-500/10 px-1.5 py-0.5 text-[10px] text-indigo-600 dark:text-indigo-400">
                          默认
                        </span>
                      )}
                      {roleSessions.length > 0 && (
                        <span className="shrink-0 text-[10px] text-muted-foreground/80">
                          · {roleSessions.length} 会话
                        </span>
                      )}
                    </div>
                    {a.role_description && (
                      <p className="truncate text-[11px] text-muted-foreground">{a.role_description}</p>
                    )}
                  </div>

                  {/* Per-Agent More Menu */}
                  <div className="relative shrink-0" data-drawer-menu>
                    <button
                      type="button"
                      aria-label={`操作 ${a.name}`}
                      aria-haspopup="menu"
                      aria-expanded={agentMenuId === a.agent_id}
                      onClick={() => setAgentMenuId((cur) => (cur === a.agent_id ? null : a.agent_id))}
                      className={`rounded-lg p-1 text-muted-foreground transition-opacity hover:bg-muted hover:text-foreground ${
                        agentMenuId === a.agent_id ? "opacity-100" : "opacity-60 group-hover/row:opacity-100"
                      }`}
                    >
                      <Ellipsis className="size-4" />
                    </button>
                    {agentMenuId === a.agent_id && (
                      <div
                        role="menu"
                        className="absolute right-0 top-full z-30 mt-1 min-w-36 rounded-xl border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
                      >
                        {a.enabled && onOpenManagedSession && (
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setAgentMenuId(null);
                              resetSessionForm(a.agent_id);
                            }}
                            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                          >
                            <MessageSquarePlus className="size-3.5 text-muted-foreground" />
                            发起托管会话
                          </button>
                        )}
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => void handleOpenEditAgent(a)}
                          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                        >
                          <Pencil className="size-3.5 text-muted-foreground" />
                          编辑配置
                        </button>
                        {!a.is_default && (
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => void handleSetDefaultAgent(a)}
                            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-muted"
                          >
                            <Star className="size-3.5 text-muted-foreground" />
                            设为默认响应者
                          </button>
                        )}
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => void handleRemoveAgent(a)}
                          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-destructive hover:bg-destructive/10"
                        >
                          <Trash2 className="size-3.5" />
                          移除成员
                        </button>
                      </div>
                    )}
                  </div>
                </div>

                {creatingSessionAgentId === a.agent_id && (
                  <form
                    onSubmit={(e) => void handleCreateManagedSession(e, a.agent_id)}
                    className="ml-9 space-y-1.5 rounded-xl border border-border/70 bg-muted/30 p-2.5"
                  >
                    <input
                      type="text"
                      autoFocus
                      value={sessionTitleDraft}
                      disabled={busy}
                      onChange={(e) => {
                        creation.current = null;
                        setSessionTitleDraft(e.target.value);
                      }}
                      placeholder="任务主题（如：Q3 竞品调研）"
                      className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:border-foreground/40"
                    />
                    <textarea
                      rows={2}
                      value={sessionPromptDraft}
                      disabled={busy}
                      onChange={(e) => {
                        creation.current = null;
                        setSessionPromptDraft(e.target.value);
                      }}
                      placeholder="初始任务指令（可选，留空为待命）"
                      className="w-full resize-none rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:border-foreground/40"
                    />
                    <div className="flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => resetSessionForm(null)}
                        className="rounded-lg px-2 py-1 text-[11px] text-muted-foreground hover:bg-muted"
                      >
                        取消
                      </button>
                      <button
                        type="submit"
                        disabled={busy || !sessionTitleDraft.trim()}
                        className="rounded-lg bg-neutral-900 px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-40 dark:bg-neutral-100 dark:text-neutral-900"
                      >
                        创建并启动
                      </button>
                    </div>
                  </form>
                )}

                {roleSessions.length > 0 && onOpenManagedSession && (
                  <div className="ml-9 space-y-0.5 pb-1">
                    {roleSessions.slice(0, 4).map((sess) => {
                      const dotClass =
                        sess.session_status === "running"
                          ? "bg-sky-500 animate-pulse"
                          : sess.session_status === "waiting"
                            ? "bg-violet-500"
                            : sess.session_status === "paused"
                              ? "bg-amber-500"
                              : sess.session_status === "failed"
                                ? "bg-rose-500"
                                : "bg-emerald-500/70";
                      return (
                        <button
                          key={sess.conversation_id}
                          type="button"
                          data-testid={`drawer-managed-session-${sess.conversation_id}`}
                          onClick={() => {
                            onClose();
                            onOpenManagedSession(sess.conversation_id, sess.branch_id);
                          }}
                          className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-left text-[11px] text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
                        >
                          <span className={`size-1.5 shrink-0 rounded-full ${dotClass}`} />
                          <span className="min-w-0 flex-1 truncate">{sess.title}</span>
                          {sess.control_owner === "user" && (
                            <span className="shrink-0 text-[10px] text-foreground/70">已接管</span>
                          )}
                          <ArrowUpRight className="size-3 shrink-0 opacity-50" />
                        </button>
                      );
                    })}
                  </div>
                )}
                </div>
                );
              })}
            </div>
          )}
        </section>

        {/* 2. Human Members */}
        <section className="space-y-1.5">
          <div className="flex items-center justify-between gap-1 px-1.5">
            <span className="text-[11px] font-medium text-muted-foreground">
              成员 ({members.length})
            </span>
            <div className="flex items-center gap-0.5">
              {canCreateInvite && (
                <button
                  type="button"
                  data-testid="copy-group-invite-link"
                  disabled={inviteCopying}
                  onClick={() => void handleCopyInviteLink()}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-45"
                >
                  {inviteCopied ? (
                    <Check className="size-3 text-emerald-600 dark:text-emerald-400" />
                  ) : (
                    <Link2 className="size-3" />
                  )}
                  {inviteCopied ? "已复制" : "复制邀请链接"}
                </button>
              )}
              {invitableMembers.length > 0 && (
                <button
                  type="button"
                  onClick={() => setInviteOpen((prev) => !prev)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <UserPlus className="size-3" />
                  邀请
                </button>
              )}
            </div>
          </div>

          <div className="space-y-0.5">
            {members.map((m) => (
              <div
                key={m.principal_id}
                className="group/mrow flex items-center gap-2.5 rounded-xl px-2 py-1.5 hover:bg-muted/40"
              >
                <UserAvatar
                  name={m.display_name || m.email}
                  principalId={m.principal_id}
                  currentUserPrincipalId={session.principalId}
                  size="sm"
                />
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium text-foreground">{m.display_name || m.email}</div>
                  {m.email && <div className="truncate text-[11px] text-muted-foreground">{m.email}</div>}
                </div>
                {m.principal_id !== session.principalId && m.principal_id !== group?.created_by && (
                  <button
                    type="button"
                    aria-label={`移出成员 ${m.display_name || m.email}`}
                    onClick={() => void groupsApi(session).removeMember(groupId, m.principal_id).then(sync)}
                    className="rounded-lg p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-muted hover:text-destructive group-hover/mrow:opacity-100"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>

          {inviteOpen && invitableMembers.length > 0 && (
            <div className="flex items-center gap-1.5 px-1 pt-1">
              <select
                value={invitePid}
                onChange={(e) => setInvitePid(e.target.value)}
                className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2 py-1.5 text-xs"
              >
                <option value="">选择组织成员…</option>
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
                className="rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background disabled:opacity-40"
              >
                添加
              </button>
            </div>
          )}
        </section>

        {/* 3. Shared Knowledge Entry (Status Row -> Expand on Click) */}
        <section className="space-y-1 border-t border-border/60 pt-3">
          <button
            type="button"
            aria-expanded={knowledgeOpen}
            onClick={() => setKnowledgeOpen((prev) => !prev)}
            className="flex w-full items-center justify-between rounded-xl px-2 py-2 text-left transition-colors hover:bg-muted/50"
          >
            <span className="inline-flex items-center gap-2 font-medium text-foreground">
              <BookOpen className="size-3.5 text-muted-foreground" />
              共享知识库
            </span>
            <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              {authorizedCount > 0 ? `已授权 ${authorizedCount} 个` : "未配置"}
              {knowledgeOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
            </span>
          </button>

          {knowledgeOpen && (
            <div className="space-y-1 px-2 pt-1">
              {orgSpaces.length === 0 ? (
                <p className="py-1 text-[11px] text-muted-foreground">当前组织暂无共享知识库。</p>
              ) : (
                orgSpaces.map((sp) => {
                  const checked = group?.knowledge_space_ids.includes(sp.space_id) ?? false;
                  return (
                    <label
                      key={sp.space_id}
                      className="flex cursor-pointer items-center justify-between rounded-lg px-2 py-1.5 hover:bg-muted/50"
                    >
                      <span className="truncate text-foreground">{sp.name}</span>
                      <input type="checkbox" checked={checked} onChange={() => void toggleSpace(sp.space_id)} />
                    </label>
                  );
                })
              )}
            </div>
          )}

          {/* 4. Advanced Settings Entry (Collapsed by Default) */}
          <button
            type="button"
            aria-expanded={advancedOpen}
            onClick={() => setAdvancedOpen((prev) => !prev)}
            className="flex w-full items-center justify-between rounded-xl px-2 py-2 text-left transition-colors hover:bg-muted/50"
          >
            <span className="inline-flex items-center gap-2 font-medium text-foreground">
              <SlidersHorizontal className="size-3.5 text-muted-foreground" />
              高级设置
            </span>
            {advancedOpen ? (
              <ChevronDown className="size-3.5 text-muted-foreground" />
            ) : (
              <ChevronRight className="size-3.5 text-muted-foreground" />
            )}
          </button>

          {advancedOpen && (
            <form onSubmit={(e) => void handleSaveAdvanced(e)} className="space-y-2.5 px-2 pt-1">
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground">群组说明</label>
                <input
                  type="text"
                  value={descDraft}
                  onChange={(e) => setDescDraft(e.target.value)}
                  placeholder="可选，简述群组目标"
                  className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground/40"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-1 text-[11px] text-muted-foreground">
                  <span>最大协作轮数</span>
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={roundsDraft}
                    onChange={(e) => setRoundsDraft(Number(e.target.value) || 1)}
                    className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground"
                  />
                </label>
                <label className="space-y-1 text-[11px] text-muted-foreground">
                  <span>最大委派深度</span>
                  <input
                    type="number"
                    min={1}
                    max={4}
                    value={depthDraft}
                    onChange={(e) => setDepthDraft(Number(e.target.value) || 1)}
                    className="w-full rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground"
                  />
                </label>
              </div>
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-lg bg-foreground px-3 py-1 text-[11px] font-medium text-background disabled:opacity-40"
                >
                  保存设置
                </button>
              </div>
            </form>
          )}
        </section>
      </div>

      {/* Compact Privacy Status Footer (Click or Hover for Details) */}
      <div className="border-t border-border/60 px-4 py-2.5">
        <button
          type="button"
          title="群组 Agent 仅访问本群对话与显式授权的组织共享资料，绝不读取任何成员的个人记忆、私有文件或个人凭证。"
          onClick={() => setPrivacyExpanded((prev) => !prev)}
          className="flex w-full items-center gap-1.5 text-left text-[11px] text-muted-foreground transition-colors hover:text-foreground"
        >
          <ShieldCheck className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
          <span className="truncate">仅访问本群对话与已授权组织资料</span>
        </button>
        {privacyExpanded && (
          <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
            群组 Agent 严格隔离个人隐私，绝不读取任何成员的个人长期记忆、私有文件或个人凭证。
          </p>
        )}
      </div>
    </aside>
  );
}
