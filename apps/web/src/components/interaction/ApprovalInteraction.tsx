"use client";

import {
  ChevronDown,
  FileText,
  Globe2,
  Loader2,
  ShieldAlert,
  Terminal,
} from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Item, ItemActions, ItemContent, ItemMedia, ItemTitle } from "@/components/ui/item";
import type { PendingToolCall } from "@/lib/api";
import { cn } from "@/lib/utils";

export type ApprovalDecision = {
  tool_call_id: string;
  decision: "approve" | "reject";
};

const DESTRUCTIVE = /删除|移除|清空|覆盖|格式化|转账|支付|删除文件|drop table|truncate|rm\s+-rf|remove|delete|destroy/i;

function summaryFor(call: PendingToolCall): string {
  const description = call.description?.trim() ?? "";
  if (description && !/^操作[:：]/.test(description) && description !== call.name) {
    return description;
  }
  if (call.name === "execute") return "运行本地命令";
  if (call.name === "write_file" || call.name === "edit_file" || call.name === "apply_patch") return "修改工作区文件";
  if (["read_file", "ls", "glob", "grep"].includes(call.name)) return "读取工作区文件";
  if (["web_search", "web_fetch", "knowledge_search"].includes(call.name)) return "检索相关资料";
  if (call.name === "delete_file") return "删除工作区文件";
  if (call.name === "start_task") return "委派子任务";
  return "调用外部工具";
}

function isHighRisk(call: PendingToolCall): boolean {
  // Strictly obey server-trusted risk_level when provided; fail closed if omitted.
  if (call.risk_level === "high") return true;
  if (call.risk_level === "standard") return false;
  return (
    call.name.startsWith("mcp__") ||
    call.name === "execute" ||
    DESTRUCTIVE.test(`${call.name} ${call.description ?? ""}`)
  );
}

function ToolIcon({ name }: { name: string }) {
  if (["web_search", "web_fetch", "knowledge_search"].includes(name)) return <Globe2 />;
  if (["write_file", "edit_file", "delete_file", "apply_patch"].includes(name)) return <FileText />;
  if (name === "execute") return <Terminal />;
  return <ShieldAlert />;
}

export function ApprovalInteraction({
  calls,
  busy = false,
  error,
  onSubmit,
}: {
  calls: PendingToolCall[];
  busy?: boolean;
  error?: string | null;
  onSubmit: (decisions: ApprovalDecision[]) => void;
}) {
  const [decisions, setDecisions] = useState<Record<string, "approve" | "reject">>({});
  const modal = useModalHost();
  const pending = React.useRef<AbortController | null>(null);
  const [expanded, setExpanded] = useState(false);

  const callKey = useMemo(() => JSON.stringify(calls.map(({ tool_call_id, name, description }) => [tool_call_id, name, description])), [calls]);
  useEffect(() => {
    setDecisions({});
    setExpanded(false);
    return () => pending.current?.abort();
  }, [callKey]);

  const allDecided = calls.length > 0 && calls.every((call) => decisions[call.tool_call_id]);
  const approvedCount = calls.filter((call) => decisions[call.tool_call_id] === "approve").length;
  const rejectedCount = calls.filter((call) => decisions[call.tool_call_id] === "reject").length;

  const decide = (id: string, decision: "approve" | "reject") => {
    setDecisions((current) => ({ ...current, [id]: decision }));
  };

  const requestApprove = async (call?: PendingToolCall) => {
    if (call && !isHighRisk(call)) {
      decide(call.tool_call_id, "approve");
      return;
    }
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    const destructive = call ? isHighRisk(call) : calls.some(isHighRisk);
    const accepted = await modal.confirm({
      title: !call ? `确认允许全部 ${calls.length} 项操作？` : destructive ? "确认高风险操作" : "确认允许此操作",
      description: call ? summaryFor(call) : calls.map(summaryFor).join("\n"),
      action: "允许执行",
      destructive,
    }, controller.signal);
    if (!accepted || controller.signal.aborted) return;
    if (call) decide(call.tool_call_id, "approve");
    else setDecisions(Object.fromEntries(calls.map((item) => [item.tool_call_id, "approve" as const])));
  };

  const renderCall = (call: PendingToolCall) => {
    const decision = decisions[call.tool_call_id];
    return (
      <Item key={call.tool_call_id} variant="outline" size="sm" className="flex-wrap items-start">
        <ItemMedia variant="icon" className={cn("mt-0.5 text-muted-foreground", isHighRisk(call) && "text-destructive")}>
          <ToolIcon name={call.name} />
        </ItemMedia>
        <ItemContent className="min-w-[min(100%,7rem)]">
          <ItemTitle className="whitespace-normal [overflow-wrap:anywhere]">{summaryFor(call)}</ItemTitle>
        </ItemContent>
        <ItemActions className="self-center">
          {decision ? (
            <div className="flex items-center gap-2">
              <Badge variant={decision === "approve" ? "secondary" : "outline"}>
                {decision === "approve" ? "已允许" : "已拒绝"}
              </Badge>
              <Button type="button" size="xs" variant="ghost" disabled={busy} onClick={() => {
                setDecisions((current) => {
                  const next = { ...current };
                  delete next[call.tool_call_id];
                  return next;
                });
              }}>
                更改
              </Button>
            </div>
          ) : (
            <div className="flex items-center gap-1.5">
              <Button type="button" size="xs" variant="outline" disabled={busy} onClick={() => decide(call.tool_call_id, "reject")}>
                拒绝
              </Button>
              <Button type="button" size="xs" disabled={busy} onClick={() => requestApprove(call)}>
                允许
              </Button>
            </div>
          )}
        </ItemActions>
      </Item>
    );
  };

  const visibleCalls = calls.slice(0, 2);
  const hiddenCalls = calls.slice(2);

  return (
    <section aria-label="待确认操作" aria-busy={busy || undefined} className="rounded-xl border border-border bg-card p-3 text-card-foreground">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 px-0.5">
        <div className="flex items-center gap-2">
          <ShieldAlert className="size-4 text-muted-foreground" />
          <span className="text-sm font-medium">待确认操作</span>
          {calls.length > 1 && <Badge variant="outline">{calls.length} 项</Badge>}
        </div>
        <span className="text-xs text-muted-foreground">
          {approvedCount > 0 ? `允许 ${approvedCount}` : ""}
          {approvedCount > 0 && rejectedCount > 0 ? " · " : ""}
          {rejectedCount > 0 ? `拒绝 ${rejectedCount}` : ""}
        </span>
      </div>

      <div className="flex flex-col gap-2">{visibleCalls.map(renderCall)}</div>

      {hiddenCalls.length > 0 && (
        <Collapsible open={expanded} onOpenChange={setExpanded}>
          <CollapsibleTrigger className="mt-2 flex w-fit items-center gap-1 rounded-md px-0.5 text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50">
            <ChevronDown className={cn("size-3.5 transition-transform", expanded && "rotate-180")} />
            {expanded ? "收起" : `展开其余 ${hiddenCalls.length} 项`}
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className="mt-2 flex flex-col gap-2">{hiddenCalls.map(renderCall)}</div>
          </CollapsibleContent>
        </Collapsible>
      )}

      {error && <p className="mt-2 text-xs text-destructive">{error}</p>}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
        {calls.length > 1 && <div className="flex flex-wrap items-center gap-1.5">
          <Button type="button" size="xs" variant="ghost" disabled={busy} onClick={() => void requestApprove()}>
            全部允许
          </Button>
          <Button type="button" size="xs" variant="ghost" disabled={busy} onClick={() => {
            setDecisions(Object.fromEntries(calls.map((call) => [call.tool_call_id, "reject" as const])));
          }}>
            全部拒绝
          </Button>
        </div>}
        <Button
          type="button"
          size="sm"
          className="ml-auto"
          disabled={busy || !allDecided}
          onClick={() => onSubmit(calls.map((call) => ({ tool_call_id: call.tool_call_id, decision: decisions[call.tool_call_id] })))}
        >
          {busy && <Loader2 className="size-4 animate-spin" />}
          提交决定
        </Button>
      </div>
    </section>
  );
}
