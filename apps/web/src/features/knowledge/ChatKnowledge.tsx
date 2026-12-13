"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { BookOpen, Check, Paperclip } from "lucide-react";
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

export function KnowledgeSources({ session, run, answer }: { session: AuthSession; run: string; answer: string }) {
  const api = knowledgeApi(session);
  const keys = extractKnowledgeCitationKeys(answer);
  const sources = useQuery({
    queryKey: ["knowledge-sources", session.tenantId, session.principalId, run],
    queryFn: () => api.sources(run),
    enabled: keys.size > 0,
    gcTime: 0,
  });
  const download = useMutation({ mutationFn: api.download });
  if (!keys.size || sources.isPending) return null;
  const cited = sources.data?.filter(s => keys.has(s.key)) ?? [];
  return (
    <details className="space-y-2 rounded-xl border border-border/60 bg-background/60 px-3 py-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer select-none font-medium hover:text-foreground">
        来源引用 · {cited.length}
      </summary>
      <div className="space-y-2 pt-1">
        {cited.map(s => <details key={s.key} className="space-y-1">
          <summary className="cursor-pointer [overflow-wrap:anywhere] hover:text-foreground">
            [{s.key}] {s.filename} · {s.location}
          </summary>
          <p className="my-2 whitespace-pre-wrap border-l-2 border-border pl-3 leading-relaxed text-foreground/90 [overflow-wrap:anywhere]">
            {s.text}
          </p>
          <button
            type="button"
            disabled={download.isPending}
            onClick={() => download.mutate(s)}
            className="inline-flex max-w-full items-center gap-1 text-left text-xs text-muted-foreground hover:text-foreground hover:underline"
          >
            <Paperclip className="size-3 shrink-0" />
            <span className="truncate">下载原件 · {s.filename}</span>
          </button>
        </details>)}
        {cited.length < keys.size && <span>部分引用无法核对</span>}
        {download.isError && <p role="alert" className="text-destructive">无法下载原件，请检查文件权限。</p>}
      </div>
    </details>
  );
}
