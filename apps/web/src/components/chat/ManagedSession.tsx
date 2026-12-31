"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Pause } from "lucide-react";
import { useEffect, useState } from "react";
import { groupKeys } from "@/features/groups/groupFeed";
import { sessionStatus } from "@/features/groups/sessionStatus";
import {
  groupsApi, redelegateConversation, sendRunCommand, takeoverConversation,
  type AuthSession, type ConversationItem,
} from "@/lib/api";
import { HttpError } from "@/lib/api/transport";
import { useWorkspaceStore } from "@/lib/store";

type ControlAction = "takeover" | "redelegate" | "pause" | "continue" | "cancel" | "steer";

export function expectedControlVersion(detail: ConversationItem | undefined, conversationId: string | null) {
  if (!conversationId) return undefined;
  if (detail?.conversation_id !== conversationId) throw new Error("请等待会话加载完成");
  if (detail.manager_kind !== "group_agent") return undefined;
  if (detail.control_version == null || !Number.isSafeInteger(detail.control_version) || detail.control_version < 1) {
    throw new Error("请刷新会话后重试");
  }
  return detail.control_version;
}

export function useSessionControls(
  session: AuthSession | null,
  detail: ConversationItem | undefined,
  conversationId: string | null,
  branchId: string | null,
  runId: string | null,
  isRunning: boolean,
  pending: boolean,
  subscribe: (runId: string, branchId: string, conversationId: string) => void,
  onTakeover?: () => void,
) {
  const client = useQueryClient();
  const patchRun = useWorkspaceStore(state => state.patchRun);
  const [controlBusy, setControlBusy] = useState(false);
  const [controlError, setControlError] = useState<string | null>(null);
  useEffect(() => { setControlError(null); }, [branchId, runId]);

  const managed = detail?.manager_kind === "group_agent";
  const isDefault = managed && branchId === detail.default_branch_id;
  const canCancelQueued = isDefault && detail.session_status === "queued" && detail.latest_run_id === null && !!detail.task_id;
  const waitingRun = isDefault && detail.execution_status === "RUNNING" && detail.latest_run_status === "COMPLETED"
    ? detail.latest_run_id : null;
  const locked = managed && detail.control_owner === "agent" && !pending;
  const active = locked && (isRunning || detail.session_status === "running");
  async function control(action: ControlAction, instruction?: string) {
    if (!session || controlBusy || !conversationId) return;
    const cid = conversationId;
    const detailKey = ["conversation-detail", session.tenantId, session.principalId, cid];
    setControlBusy(true);
    setControlError(null);
    try {
      const version = expectedControlVersion(detail, cid);
      const gid = detail?.manager_group_id;
      if (action === "takeover" || action === "redelegate") {
        if (!managed || version == null) throw new Error("请刷新会话后重试");
        const transfer = action === "takeover" ? takeoverConversation : redelegateConversation;
        const updated = await transfer(session, cid, version);
        client.setQueryData<ConversationItem>(detailKey, prev => ({ ...prev, ...updated }));
        if (action === "takeover" && onTakeover) window.requestAnimationFrame(onTakeover);
      } else {
        if (!branchId || (!runId && !(action === "cancel" && (canCancelQueued || waitingRun)))) return;
        let resumedRunId = runId;
        if (isDefault) {
          if (!gid || version == null) throw new Error("请刷新会话后重试");
          const api = groupsApi(session);
          const command = {
            expected_version: version,
            expected_run_id: canCancelQueued ? null : waitingRun ?? runId,
            ...(canCancelQueued ? { expected_task_id: detail.task_id! } : {}),
            idempotency_key: `${action}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
          };
          if (action === "steer") {
            await api.instructManagedSession(gid, cid, { ...command, instruction: instruction!.trim(), mode: "steer" });
          } else {
            const result = await api.controlManagedSession(gid, cid, { ...command, action: action === "continue" ? "resume" : action });
            if (action === "continue" && typeof result.run_id === "string") resumedRunId = result.run_id;
          }
        } else if (runId) {
          await sendRunCommand(session, runId, action, action === "steer" ? { text: instruction!.trim() } : {}, version);
        }
        if (action === "continue" && resumedRunId) {
          if (resumedRunId !== runId) useWorkspaceStore.getState().beginRun(branchId, resumedRunId);
          patchRun(branchId, resumedRunId, () => ({ activeRunStatus: "RECOVERING", pendingInteraction: null }));
          subscribe(resumedRunId, branchId, cid);
        } else if (action === "cancel" && runId && !canCancelQueued && !waitingRun) {
          patchRun(branchId, runId, () => ({ activeRunStatus: isRunning ? "CANCELLING" : "CANCELLED", pendingInteraction: null }));
        }
      }
    } catch (error) {
      setControlError(error instanceof HttpError && error.status === 409 ? "会话状态已变化，请重试" : "操作失败，请稍后重试");
    } finally {
      if (managed) {
        void client.invalidateQueries({ queryKey: detailKey });
        if (detail.manager_group_id) {
          const keys = groupKeys(session, detail.manager_group_id);
          void client.invalidateQueries({ queryKey: keys.sessions });
          void client.invalidateQueries({ queryKey: keys.tasks });
          void client.invalidateQueries({ queryKey: keys.messages });
        }
      }
      setControlBusy(false);
    }
  }
  return {
    control, controlBusy, controlError, setControlError, isManagedSession: managed, canCancelQueued, canCancelWorkflow: !!waitingRun,
    isTakeoverActive: active, isManagedIdleLocked: locked && !active,
    steer: (text: string) => { if (text.trim()) void control("steer", text); },
  };
}

export function ManagedSessionHeader({ detail, principalId, busy, canPause, canCancelQueued, canCancelWorkflow, onOpenGroup, control }: {
  detail: ConversationItem;
  principalId?: string;
  busy: boolean;
  canPause: boolean;
  canCancelQueued: boolean;
  canCancelWorkflow: boolean;
  onOpenGroup: (groupId: string) => void;
  control: (action: ControlAction) => void;
}) {
  const delegated = detail.control_owner === "agent";
  const status = sessionStatus(detail.session_status);
  const owner = delegated ? "角色托管中" : detail.control_principal_id === principalId ? "你已接手" : "成员已接管";
  return (
    <div data-testid="managed-session-header"
      className="mx-auto flex w-full min-w-0 max-w-3xl shrink-0 flex-wrap items-center gap-x-2 gap-y-1 px-3 py-1.5 text-xs text-muted-foreground">
      {detail.manager_group_id && (
        <button type="button" data-testid="managed-session-back-group" aria-label={`返回群聊 ${detail.group_name ?? ""}`}
          onClick={() => onOpenGroup(detail.manager_group_id!)}
          className="inline-flex max-w-full cursor-pointer items-center gap-1 rounded-full px-2 py-1 hover:bg-muted hover:text-foreground">
          <ArrowLeft className="size-3.5 shrink-0" />
          <span className="max-w-32 truncate">{detail.group_name || "返回群聊"}</span>
        </button>
      )}
      <div className="min-w-0 flex-1 basis-44">
        <p className="truncate font-medium text-foreground" title={detail.title}>{detail.title}</p>
        <div className="flex flex-wrap gap-x-2 text-[11px]">
          <span className="truncate" title={detail.agent_name ?? undefined}>执行 · {detail.agent_name || "群组角色"}</span>
          {detail.coordinator_name && <span className="truncate" title={detail.coordinator_name}>协调 · {detail.coordinator_name}</span>}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span data-testid="managed-session-control-badge">{owner}</span>
        {status && <span className={status.textClass}>{status.label}</span>}
        {(canCancelQueued || canCancelWorkflow) && <button type="button" disabled={busy} onClick={() => control("cancel")}
          className="cursor-pointer rounded-full border px-2 py-1 hover:bg-muted disabled:opacity-50">
          {canCancelWorkflow ? "取消工作流" : "取消排队"}
        </button>}
        {canPause && <button type="button" disabled={busy} onClick={() => control("pause")}
          className="inline-flex cursor-pointer items-center gap-1 rounded-full border px-2 py-1 hover:bg-muted disabled:opacity-50">
          <Pause className="size-3" />暂停
        </button>}
        {!delegated && <button type="button" data-testid="managed-session-redelegate-btn" disabled={busy}
          onClick={() => control("redelegate")}
          className="cursor-pointer rounded-full border px-2 py-1 text-foreground hover:bg-muted disabled:opacity-50">
          交回托管
        </button>}
      </div>
    </div>
  );
}
