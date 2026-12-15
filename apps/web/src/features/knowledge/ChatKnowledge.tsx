"use client";

import { useQuery } from "@tanstack/react-query";
import { BookOpen, Check } from "lucide-react";
import { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type AuthSession, type KnowledgeSpace, knowledgeApi } from "@/lib/api";

export function extractKnowledgeCitationKeys(answer: string): Set<string> {
  const keys = new Set<string>();
  for (const group of answer.matchAll(/(?:\[|【)([^\]】]*K\d+[^\]】]*)(?:\]|】)/g)) {
    for (const keyMatch of group[1].matchAll(/\b(K\d+)\b/g)) {
      keys.add(keyMatch[1]);
    }
  }
  return keys;
}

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
      <h2 className="font-semibold">限定本次任务的知识来源</h2>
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
