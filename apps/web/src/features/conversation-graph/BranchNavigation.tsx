"use client";

import dynamic from "next/dynamic";
import { BranchComparisonDialog } from "./BranchComparisonDialog";
import { Archive, ArchiveRestore, Check, GitBranch, Pencil, X } from "lucide-react";
import { useState } from "react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { updateBranch, type AuthSession, type BranchItem } from "@/lib/api";
import { useQueryClient } from "@tanstack/react-query";

const ConversationGraph = dynamic(() => import("./ConversationGraph"), { ssr: false });

export function BranchNameDialog({ resolve, initialName, action }: ModalComponentProps<string> & {
  initialName: string;
  action: string;
}) {
  const [name, setName] = useState(initialName);
  return (
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); if (name.trim()) resolve(name.trim()); }}>
      <label className="block space-y-3">
        <span className="font-medium">分支名称</span>
        <Input autoFocus required maxLength={80} value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      <div className="flex justify-end"><Button type="submit" disabled={!name.trim()}>{action}</Button></div>
    </form>
  );
}

export function BranchNavigation({ session, conversation, branches, current, select, waiting }: {
  session: AuthSession;
  conversation: string;
  branches: BranchItem[];
  current: string;
  select: (branch: string) => void;
  waiting: Set<string>;
}) {
  const [open, setOpen] = useState(false);
  const modal = useModalHost();
  const client = useQueryClient();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function change(branch: BranchItem, rename: boolean) {
    const name = rename ? await modal.open(BranchNameDialog, { initialName: branch.name, action: "保存" }) : null;
    if (rename && !name) return;
    setBusy(true);
    setError("");
    try {
      await updateBranch(session, branch.branch_id, name ? { name } : { archived: !branch.archived });
      await client.invalidateQueries({ queryKey: ["branches", conversation] });
    } catch {
      setError(!rename && !branch.archived ? "未能归档，请检查分支是否有未结束的任务。" : "未能更新分支。");
    } finally {
      setBusy(false);
    }
  }
  if (branches.length < 2) return null;
  const children = new Map<string | null, BranchItem[]>();
  for (const branch of branches) {
    const parent = branch.parent_branch_id;
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent)!.push(branch);
  }
  const label = (branch?: BranchItem) => branch?.is_default ? "主干" : branch?.name;
  function tree(parent: string | null, depth: number): React.ReactNode {
    return children.get(parent)?.map(branch => (
      <li key={branch.branch_id}>
        <div className="flex items-center">
        <button type="button" aria-current={branch.branch_id === current ? "page" : undefined}
          className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-muted aria-[current=page]:bg-muted"
          style={{ paddingInlineStart: 8 + Math.min(depth, 6) * 14 }}
          onClick={() => { select(branch.branch_id); setOpen(false); }}>
          <GitBranch className="size-4 shrink-0 text-muted-foreground" />
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{label(branch)}{branch.archived && " · 已归档"}</span>
          {waiting.has(branch.branch_id) && <span className="text-xs text-amber-600">待处理</span>}
          {branch.branch_id === current && <Check className="size-4 shrink-0" />}
        </button>
        {!branch.is_default && (
          <>
            <Button variant="ghost" size="icon" aria-label={`重命名 ${branch.name}`} disabled={busy}
              onClick={() => void change(branch, true)}><Pencil /></Button>
            <Button variant="ghost" size="icon" aria-label={`${branch.archived ? "恢复" : "归档"} ${branch.name}`}
              disabled={busy} onClick={() => void change(branch, false)}>
              {branch.archived ? <ArchiveRestore /> : <Archive />}
            </Button>
          </>
        )}
        </div>
        {children.has(branch.branch_id) && <ul>{tree(branch.branch_id, depth + 1)}</ul>}
      </li>
    ));
  }
  return (
    <div className="flex justify-end">
      <Button variant="ghost" className="max-w-[65%]" aria-label="切换分支" aria-expanded={open} onClick={() => setOpen(!open)}>
        <GitBranch /><span className="truncate">{label(branches.find(b => b.branch_id === current))}</span>
        {waiting.size > 0 && <span className="text-xs text-amber-600">{waiting.size} 待处理</span>}
      </Button>
      {open && <nav aria-label="对话分支" onKeyDown={e => { if (e.key === "Escape") setOpen(false); }}
        className="absolute right-2 top-2 z-30 max-h-[80%] w-72 max-w-[95%] overflow-auto rounded-2xl border bg-background p-3 shadow-lg">
        <div className="mb-2 flex items-center justify-between pl-2 text-sm font-medium">对话分支
          <Button variant="ghost" aria-label="关闭分支" onClick={() => setOpen(false)}><X /></Button>
        </div>
        <ul>{tree(null, 0)}</ul>
        <Button className="mt-2 w-full" variant="outline" onClick={async () => {
          setOpen(false);
          const branch = await modal.open(ConversationGraph, { session, branches, current, conversation }, { wide: true });
          if (branch) select(branch);
        }}>对话图谱</Button>
        {!branches.find(b => b.branch_id === current)?.archived && (
          <Button className="mt-2 w-full" variant="outline" onClick={() => {
            setOpen(false);
            void modal.open(BranchComparisonDialog, { session, branches, target: current });
          }}>比较分支</Button>
        )}
        {error && <p role="alert" className="p-2 text-xs text-destructive">{error}</p>}
      </nav>}
    </div>
  );
}
