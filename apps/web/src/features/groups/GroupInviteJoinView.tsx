"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Bot, CheckCircle2, Loader2, Users } from "lucide-react";
import React, { useState } from "react";

import {
  type AuthSession,
  type GroupInviteAcceptResult,
  groupsApi,
} from "@/lib/api";

export function GroupInviteJoinView({
  session,
  token,
  onJoined,
  onBackToGroups,
}: {
  session: AuthSession;
  token: string;
  onJoined: (result: GroupInviteAcceptResult) => Promise<void> | void;
  onBackToGroups: () => void;
}) {
  const queryClient = useQueryClient();
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState<string | null>(null);

  const { data: preview, isLoading, isError, error } = useQuery({
    queryKey: ["group-invite-preview", session.principalId, token],
    queryFn: () => groupsApi(session).previewInvite(token),
    retry: false,
  });

  const handleJoin = async () => {
    if (!preview || joining) return;
    setJoining(true);
    setJoinError(null);
    try {
      const result = await groupsApi(session).acceptInvite(token);
      void queryClient.invalidateQueries({ queryKey: ["groups"] });
      await onJoined(result);
    } catch (err) {
      setJoinError(err instanceof Error ? err.message : "加入群聊失败");
    } finally {
      setJoining(false);
    }
  };

  return (
    <section
      data-testid="group-invite-join-view"
      className="flex min-h-0 flex-1 flex-col items-center justify-center p-6"
    >
      <div className="w-full max-w-md rounded-2xl border border-border/80 bg-background p-6 shadow-sm">
        {isLoading ? (
          <div className="flex flex-col items-center gap-3 py-8 text-xs text-muted-foreground">
            <Loader2 className="size-5 animate-spin" />
            <span>正在校验邀请链接…</span>
          </div>
        ) : isError || !preview ? (
          <div className="space-y-4 text-center">
            <div className="mx-auto flex size-11 items-center justify-center rounded-full bg-destructive/10 text-destructive">
              <AlertCircle className="size-5" />
            </div>
            <div className="space-y-1">
              <h1 className="text-base font-semibold text-foreground">邀请链接不可用</h1>
              <p className="text-xs text-muted-foreground">
                {error instanceof Error ? error.message : "邀请链接不存在、已过期或已被撤销"}
              </p>
            </div>
            <button
              type="button"
              onClick={onBackToGroups}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border px-4 py-2 text-xs font-medium text-foreground hover:bg-muted"
            >
              <ArrowLeft className="size-3.5" />
              返回群聊列表
            </button>
          </div>
        ) : (
          <div className="space-y-5">
            <div className="flex flex-col items-center text-center">
              <img
                src="/group-dot-avatar.png"
                alt=""
                aria-hidden="true"
                className="mb-3 size-12 select-none object-contain"
              />
              <h1 className="text-lg font-semibold text-foreground">{preview.group_name}</h1>
              {preview.group_description && (
                <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{preview.group_description}</p>
              )}
              <div className="mt-3 flex flex-wrap items-center justify-center gap-2 text-[11px] text-muted-foreground">
                {preview.tenant_name && (
                  <span className="rounded-md bg-foreground/[0.06] px-2 py-0.5 font-medium">
                    {preview.tenant_name}
                  </span>
                )}
                <span className="inline-flex items-center gap-1">
                  <Users className="size-3" /> {preview.member_count} 位成员
                </span>
                <span aria-hidden="true">·</span>
                <span className="inline-flex items-center gap-1">
                  <Bot className="size-3" /> {preview.agent_count} 个 Agent
                </span>
              </div>
              {preview.inviter_name && (
                <p className="mt-2 text-xs text-muted-foreground">
                  由 <span className="font-medium text-foreground">{preview.inviter_name}</span> 邀请加入
                </p>
              )}
            </div>

            {!preview.can_join && preview.reason && (
              <div
                role="alert"
                className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-800 dark:text-amber-300"
              >
                {preview.reason}
              </div>
            )}

            {joinError && (
              <div
                role="alert"
                className="rounded-xl border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
              >
                {joinError}
              </div>
            )}

            <div className="flex flex-col gap-2">
              {preview.already_member ? (
                <button
                  type="button"
                  data-testid="enter-joined-group-btn"
                  disabled={joining}
                  onClick={() => void handleJoin()}
                  className="inline-flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-full bg-foreground py-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-45"
                >
                  <CheckCircle2 className="size-4" />
                  你已在群聊中，立即进入
                </button>
              ) : (
                <button
                  type="button"
                  data-testid="accept-group-invite-btn"
                  disabled={joining || !preview.can_join}
                  onClick={() => void handleJoin()}
                  className="inline-flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-full bg-foreground py-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {joining && <Loader2 className="size-3.5 animate-spin" />}
                  加入群聊
                </button>
              )}
              <button
                type="button"
                disabled={joining}
                onClick={onBackToGroups}
                className="w-full cursor-pointer rounded-full py-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                返回群聊列表
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
