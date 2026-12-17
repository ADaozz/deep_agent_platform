"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  commitReferences, fetchMessages, prepareReferences, type AuthSession, type BranchItem,
} from "@/lib/api";

export function BranchComparisonDialog({ session, branches, target, resolve }: ModalComponentProps<boolean> & {
  session: AuthSession;
  branches: BranchItem[];
  target: string;
}) {
  const [sources, setSources] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const client = useQueryClient();
  const { data, isError, isFetching, refetch } = useQuery({
    queryKey: ["compare", session.tenantId, target, sources],
    queryFn: () => prepareReferences(session, target, sources),
    enabled: !!sources.length,
    refetchOnWindowFocus: false,
    retry: false,
  });

  async function commit() {
    if (!data || saving) return;
    setSaving(true);
    try {
      await commitReferences(session, target, data.revision);
      await client.invalidateQueries({ queryKey: ["messages", target] });
      resolve(true);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-base font-medium text-foreground">跨分支引用</h2>
        <p className="text-xs text-muted-foreground">
          选择同一会话的来源分支对比最新结论并创建引用记录；仅引用结论，保留当前工作区文件，不执行工作区合并。
        </p>
      </div>
      <div className="flex flex-wrap gap-3">
        {branches.filter(b => b.branch_id !== target).map(b => (
          <label key={b.branch_id} className="flex min-w-0 items-center gap-2 text-sm [overflow-wrap:anywhere]">
            <Checkbox checked={sources.includes(b.branch_id)} disabled={saving}
              onCheckedChange={checked => {
                setFailed(false);
                setSources(checked ? [...sources, b.branch_id] : sources.filter(id => id !== b.branch_id));
              }} />
            {b.is_default ? "主干" : b.name}
          </label>
        ))}
      </div>
      {data && [data.target, ...data.sources].map((head, index) => (
        <section key={head.branch_id} className="space-y-2 rounded-xl bg-muted p-3 text-sm [overflow-wrap:anywhere]">
          <h3 className="font-medium">{index === 0 && "当前 · "}{branches.find(b => b.branch_id === head.branch_id)?.is_default ? "主干" : head.name}</h3>
          <p className="max-h-48 overflow-auto whitespace-pre-wrap">{head.content}</p>
          {head.files.map(path => <div key={path} className="text-xs text-muted-foreground">{path}</div>)}
        </section>
      ))}
      {!!data?.conflicts.length && <p className="text-sm [overflow-wrap:anywhere]">文件版本不同，引用将保留当前文件。{data.conflicts.join("、")}</p>}
      {(failed || isError) && <div role="alert" className="text-sm">请在任务结束后重新比较。
        <Button variant="ghost" onClick={() => { setFailed(false); void refetch(); }}>刷新</Button>
      </div>}
      <div className="flex justify-end">
        <Button disabled={!data || isFetching || saving || failed || isError} onClick={() => void commit()}>引用到当前分支</Button>
      </div>
    </div>
  );
}

export function ReferencedMessage({ session, branch, node }: ModalComponentProps<void> & {
  session: AuthSession; branch: BranchItem; node: string;
}) {
  const { data, isPending } = useQuery({
    queryKey: ["messages", branch.branch_id],
    queryFn: () => fetchMessages(session, branch.branch_id),
  });
  const message = data?.find(m => m.node_id === node);
  return (
    <div className="space-y-3 [overflow-wrap:anywhere]">
      <h2 className="font-medium">{branch.is_default ? "主干" : branch.name}</h2>
      <p className="whitespace-pre-wrap text-sm">{isPending ? "读取中…" : message?.content ?? "无法读取来源消息"}</p>
    </div>
  );
}
