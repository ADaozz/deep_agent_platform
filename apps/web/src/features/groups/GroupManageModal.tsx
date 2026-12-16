"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Copy,
  Link2,
  Loader2,
  RefreshCw,
  Trash2,
  UserMinus,
} from "lucide-react";
import React, { useEffect, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { UserAvatar } from "@/components/ui/user-avatar";
import { type AuthSession, type GroupItem, groupsApi } from "@/lib/api";

async function copyText(value: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fallback below
    }
  }
  if (typeof document === "undefined") return false;
  const ta = document.createElement("textarea");
  ta.value = value;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  const ok = document.execCommand("copy");
  document.body.removeChild(ta);
  return ok;
}

export function GroupManageModal({
  session,
  group,
  onClose,
  onDissolved,
}: {
  session: AuthSession;
  group: GroupItem | null;
  onClose: () => void;
  onDissolved?: (groupId: string) => void;
}) {
  const queryClient = useQueryClient();
  const groupId = group?.group_id ?? null;

  const { data: detail, isLoading, refetch } = useQuery({
    queryKey: ["group-detail", session.tenantId, session.principalId, groupId],
    queryFn: () => groupsApi(session).detail(groupId!),
    enabled: Boolean(groupId),
  });

  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmDissolve, setConfirmDissolve] = useState(false);
  const [inviteCopied, setInviteCopied] = useState(false);
  const [inviteUrl, setInviteUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setConfirmDissolve(false);
    setInviteCopied(false);
    setInviteUrl(null);
    setError(null);
  }, [groupId]);

  const members = detail?.members ?? [];
  const creatorId = detail?.group.created_by ?? group?.created_by;

  const handleCopyInvite = async (regenerate = false) => {
    if (!groupId || busyId) return;
    setBusyId(regenerate ? "regen-invite" : "copy-invite");
    setError(null);
    try {
      const inv = await groupsApi(session).createInvite(groupId, { regenerate });
      const url = `${window.location.origin}/groups/join/${inv.token}`;
      setInviteUrl(url);
      await copyText(url);
      setInviteCopied(true);
      window.setTimeout(() => setInviteCopied(false), 2400);
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成邀请链接失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleKickMember = async (principalId: string) => {
    if (!groupId || busyId) return;
    setBusyId(principalId);
    setError(null);
    try {
      await groupsApi(session).removeMember(groupId, principalId);
      await refetch();
      void queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId] });
      void queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "移出成员失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDissolve = async () => {
    if (!groupId || busyId) return;
    setBusyId("dissolve");
    setError(null);
    try {
      await groupsApi(session).dissolve(groupId);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["groups", session.tenantId] }),
        queryClient.invalidateQueries({ queryKey: ["groups-list-all", session.tenantId] }),
      ]);
      onDissolved?.(groupId);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "解散群聊失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <Dialog
      open={Boolean(group)}
      onOpenChange={(open) => {
        if (!open && !busyId) onClose();
      }}
    >
      <DialogContent
        finalFocus={false}
        data-testid="group-manage-modal"
        className="gap-0 overflow-hidden rounded-2xl p-0 sm:max-w-[460px]"
      >
        <DialogHeader className="border-b border-border/60 px-5 pt-5 pb-3.5">
          <DialogTitle className="text-[15px] font-semibold">管理群聊</DialogTitle>
          <DialogDescription className="truncate text-xs text-muted-foreground">
            {group?.name ?? ""}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 px-5 py-4">
          {error && (
            <div role="alert" className="rounded-xl bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}

          {/* Shareable Invite Link */}
          <div className="space-y-2 rounded-xl border border-border/75 bg-muted/30 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                <Link2 className="size-3.5 text-muted-foreground" />
                邀请链接
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  data-testid="manage-regen-invite-btn"
                  disabled={busyId !== null}
                  title="重新生成邀请链接"
                  onClick={() => void handleCopyInvite(true)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-border bg-background px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground disabled:opacity-45"
                >
                  <RefreshCw className={`size-3 ${busyId === "regen-invite" ? "animate-spin" : ""}`} />
                  刷新
                </button>
                <button
                  type="button"
                  data-testid="manage-copy-invite-btn"
                  disabled={busyId !== null}
                  onClick={() => void handleCopyInvite(false)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-foreground px-3 py-1 text-[11px] font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-45"
                >
                  {busyId === "copy-invite" ? (
                    <Loader2 className="size-3 animate-spin" />
                  ) : inviteCopied ? (
                    <Check className="size-3" />
                  ) : (
                    <Copy className="size-3" />
                  )}
                  {inviteCopied ? "已复制" : "复制邀请链接"}
                </button>
              </div>
            </div>
            {inviteUrl && (
              <div
                data-testid="manage-invite-url-preview"
                className="truncate rounded-lg border border-border/60 bg-background px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground select-all"
                title={inviteUrl}
              >
                {inviteUrl}
              </div>
            )}
          </div>

          {/* Member Kick Management */}
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs font-medium text-foreground">
              <span>群聊成员 ({members.length})</span>
            </div>
            {isLoading ? (
              <div className="flex items-center justify-center py-6 text-xs text-muted-foreground">
                <Loader2 className="size-4 animate-spin" />
              </div>
            ) : (
              <div className="max-h-56 space-y-1 overflow-y-auto pr-0.5">
                {members.map((m) => {
                  const isCreator = m.principal_id === creatorId;
                  return (
                    <div
                      key={m.principal_id}
                      data-testid={`manage-member-${m.principal_id}`}
                      className="flex items-center justify-between gap-2.5 rounded-xl border border-border/60 bg-background/60 px-3 py-2"
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-2.5">
                        <UserAvatar
                          name={m.display_name || m.email}
                          principalId={m.principal_id}
                          currentUserPrincipalId={session.principalId}
                          size="sm"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-xs font-medium text-foreground">
                              {m.display_name || m.email}
                            </span>
                            {isCreator && (
                              <span className="shrink-0 rounded-md bg-foreground/[0.07] px-1.5 py-0.25 text-[10px] font-medium text-muted-foreground">
                                创建者
                              </span>
                            )}
                          </div>
                          {m.email && (
                            <div className="truncate text-[11px] text-muted-foreground">{m.email}</div>
                          )}
                        </div>
                      </div>
                      {!isCreator && (
                        <button
                          type="button"
                          data-testid={`manage-kick-member-${m.principal_id}`}
                          disabled={busyId !== null}
                          onClick={() => void handleKickMember(m.principal_id)}
                          className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[11px] font-medium text-destructive transition-colors hover:border-destructive/40 hover:bg-destructive/10 disabled:opacity-45"
                        >
                          {busyId === m.principal_id ? (
                            <Loader2 className="size-3 animate-spin" />
                          ) : (
                            <UserMinus className="size-3" />
                          )}
                          踢出
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Creator-Only Dissolve Section */}
          <div className="border-t border-border/60 pt-3.5">
            {!confirmDissolve ? (
              <div className="flex items-center justify-between gap-3">
                <span className="text-xs font-medium text-foreground">解散群聊</span>
                <button
                  type="button"
                  data-testid="manage-dissolve-group-btn"
                  disabled={busyId !== null}
                  onClick={() => setConfirmDissolve(true)}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-destructive/40 bg-destructive/10 px-3.5 py-1.5 text-xs font-medium text-destructive transition-colors hover:bg-destructive hover:text-white disabled:opacity-45"
                >
                  <Trash2 className="size-3.5" />
                  解散群聊
                </button>
              </div>
            ) : (
              <div className="space-y-2.5 rounded-xl border border-destructive/35 bg-destructive/5 p-3">
                <p className="text-xs text-destructive">
                  确认解散「{group?.name}」？解散后所有成员将被移出，群聊不可恢复。
                </p>
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    disabled={busyId !== null}
                    onClick={() => setConfirmDissolve(false)}
                    className="cursor-pointer rounded-full border border-border bg-background px-3 py-1 text-xs text-foreground hover:bg-muted"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    data-testid="manage-confirm-dissolve-btn"
                    disabled={busyId !== null}
                    onClick={() => void handleDissolve()}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-destructive px-3.5 py-1 text-xs font-medium text-white hover:opacity-90 disabled:opacity-45"
                  >
                    {busyId === "dissolve" && <Loader2 className="size-3 animate-spin" />}
                    确认解散
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
