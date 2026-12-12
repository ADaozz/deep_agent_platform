"use client";

import { useQuery } from "@tanstack/react-query";
import { BookOpen, Check } from "lucide-react";
import { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type AuthSession, type KnowledgeSpace, knowledgeApi } from "@/lib/api";

export function KnowledgePicker({ session, current, resolve }: {
  session: AuthSession; current?: string;
} & ModalComponentProps<KnowledgeSpace>) {
  const [term, setTerm] = useState("");
  const spaces = useQuery({
    queryKey: ["knowledge", session.tenantId, session.principalId],
    queryFn: knowledgeApi(session).spaces,
  });
  const choices = [{ space_id: "base", name: "个人文件库" }, ...(spaces.data ?? [])]
    .filter(s => s.name.toLowerCase().includes(term.trim().toLowerCase()));
  return (
    <div className="space-y-3">
      <h2 className="font-semibold">选择本次任务的知识库</h2>
      <Input aria-label="搜索知识库" placeholder="搜索知识库" value={term} onChange={e => setTerm(e.target.value)} />
      <div className="max-h-[50vh] overflow-auto">
        {choices.map(s => <Button key={s.space_id} variant="ghost" className="w-full justify-start"
          onClick={() => resolve(s)}>
          <BookOpen /><span className="truncate">{s.name}</span>{s.space_id === current && <Check />}
        </Button>)}
        {spaces.isError && <Button variant="ghost" onClick={() => void spaces.refetch()}>重新加载知识库</Button>}
        {!choices.length && spaces.isSuccess && <p className="p-2 text-sm text-muted-foreground">没有匹配的知识库</p>}
      </div>
    </div>
  );
}

export function KnowledgeSources({ session, run, answer }: { session: AuthSession; run: string; answer: string }) {
  const keys = new Set(Array.from(answer.matchAll(/\[(K\d+)\]/g), match => match[1]));
  const sources = useQuery({
    queryKey: ["knowledge-sources", session.tenantId, session.principalId, run],
    queryFn: () => knowledgeApi(session).sources(run),
    enabled: keys.size > 0,
    gcTime: 0,
  });
  if (!keys.size || sources.isPending) return null;
  const cited = sources.data?.filter(s => keys.has(s.key)) ?? [];
  return (
    <details className="space-y-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer hover:text-foreground">知识库引用 · {cited.length}</summary>
      {cited.map(s => <details key={s.key}>
        <summary className="cursor-pointer [overflow-wrap:anywhere]">[{s.key}] {s.filename} · {s.location}</summary>
        <p className="my-2 whitespace-pre-wrap border-l-2 pl-3 leading-relaxed [overflow-wrap:anywhere]">{s.text}</p>
      </details>)}
      {cited.length < keys.size && <span>部分引用无法核对</span>}
    </details>
  );
}
