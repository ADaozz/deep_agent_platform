"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowUp, Loader2, X } from "lucide-react";
import { useMemo, useState } from "react";

import { InlineCitationPill } from "@/components/citation/InlineCitationPill";
import { type CitationRef, evidenceToCitationRef } from "@/components/citation/types";
import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { type AuthSession, knowledgeApi } from "@/lib/api";
import { useWorkspaceStore } from "@/lib/store";

export function KnowledgePanel({ session, refresh, version }: { version: string; session: AuthSession; refresh: () => void }) {
  const api = knowledgeApi(session);
  const modal = useModalHost();
  const setInspectedCitation = useWorkspaceStore((s) => s.setInspectedCitation);
  const scope = ["knowledge", session.tenantId, session.principalId];
  const [space, setSpace] = useState("base");
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [question, setQuestion] = useState("");
  const spaces = useQuery({ queryKey: scope, queryFn: api.spaces });
  const documents = useQuery({
    queryKey: [...scope, space, version], queryFn: () => api.documents(space),
    refetchInterval: query => query.state.data?.some(d =>
      !d.indexed && (d.state === "parsing" || (d.state === "pending" && query.state.dataUpdateCount < 4))
    ) ? 2000 : false,
  });
  const answer = useMutation({ mutationFn: async () => ({ ...await api.ask(space, question.trim()), version }) });
  const result = answer.data?.version === version ? answer.data : undefined;
  const { citationMap, citationList, unreferencedCitations } = useMemo(() => {
    const map = new Map<string, CitationRef>();
    const list: CitationRef[] = [];
    const raw = result?.citations ?? [];
    const ans = result?.answer ?? "";
    const unref: CitationRef[] = [];
    raw.forEach((hit, idx) => {
      const numKey = String(idx + 1);
      const kKey = `K${idx + 1}`;
      const ref = evidenceToCitationRef(hit, numKey);
      map.set(numKey, ref);
      map.set(kKey, ref);
      list.push(ref);
      const citedInline =
        ans.includes(`[${numKey}]`) ||
        ans.includes(`【${numKey}】`) ||
        ans.includes(`[${kKey}]`) ||
        ans.includes(`【${kKey}】`);
      if (!citedInline) unref.push(ref);
    });
    return { citationMap: map, citationList: list, unreferencedCitations: unref };
  }, [result]);
  const busy = useMutation({
    mutationFn: async (action: () => Promise<void>) => {
      answer.reset();
      await action();
    },
    onSettled: () => {
      void spaces.refetch();
      void documents.refetch();
    },
  });
  const pending = busy.isPending || answer.isPending;
  return (
    <div className="mb-5 space-y-3 rounded-2xl border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="检索范围" className="max-w-full truncate rounded-lg bg-background p-1 font-medium"
          value={space} disabled={pending} onChange={e => {
            setSpace(e.target.value);
            answer.reset();
            busy.reset();
          }}>
          <option value="base">个人文件库</option>
          {spaces.data?.map(s => <option key={s.space_id} value={s.space_id}>{s.name}</option>)}
        </select>
        <Button size="sm" variant="ghost" disabled={pending} onClick={() => setCreating(!creating)}>
          {creating ? "取消" : "新建知识库"}
        </Button>
        {space !== "base" && <>
          <Button size="sm" variant="ghost" disabled={pending} onClick={() => busy.mutate(async () => {
            const files = await modal.open(LibraryPickerModal, { session });
            for (const file of files ?? []) await api.include(space, file.file_id);
          })}>从文件库添加</Button>
          <label className="cursor-pointer text-xs font-medium">仅上传到此知识库
            <input type="file" className="sr-only" disabled={pending} accept=".docx,.xlsx,.pdf,.md,.txt,.pptx"
              onChange={e => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) busy.mutate(async () => { await api.upload(space, file); refresh(); });
              }} />
          </label>
        </>}
      </div>
      {creating && <form className="flex gap-2" onSubmit={e => {
        e.preventDefault();
        busy.mutate(async () => {
          const created = await api.create(name.trim());
          setSpace(created.space_id);
          setCreating(false);
          setName("");
        });
      }}>
        <Input aria-label="知识库名称" placeholder="知识库名称" maxLength={80} value={name} onChange={e => setName(e.target.value)} />
        <Button size="sm" type="submit" disabled={pending || !name.trim()}>创建</Button>
      </form>}
      {space !== "base" && documents.data && <div className="flex max-h-32 flex-wrap gap-1 overflow-auto text-xs text-muted-foreground">
        {!documents.data.length && "尚未添加资料"}
        {documents.data.map(file => <span key={file.file_id} className="flex max-w-full items-center gap-1 rounded-lg bg-muted px-2">
          <span className="truncate">{file.filename}</span>
          <Button type="button" size="icon" className="size-7" variant="ghost" disabled={pending}
            aria-label={"从知识库移除 " + file.filename} onClick={() => busy.mutate(() => api.remove(space, file.file_id))}>
            <X />
          </Button>
        </span>)}
      </div>}
      {documents.data?.filter(d => !d.indexed && d.state !== "pending").map(d => (
        <div key={d.file_id} className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className="truncate">{d.filename}</span>
          {d.state === "parsing" ? <span className="shrink-0">正在解析 · {d.chunks} 段</span>
            : d.state === "unsupported" ? <span className="shrink-0">暂不支持此格式</span>
            : <>
              <span className="shrink-0">{d.state === "interrupted" ? "处理已中断" : "无法读取文档内容"}</span>
              <Button size="sm" variant="ghost" disabled={pending}
                onClick={() => busy.mutate(async () => { await api.retry(space, d.file_id); })}>重试</Button>
            </>}
        </div>
      ))}
      <form className="flex gap-2" onSubmit={e => {
        e.preventDefault();
        if (!pending && question.trim()) { answer.mutate(); }
      }}>
        <Input aria-label="资料提问" placeholder="向资料提问" value={question} maxLength={512} disabled={pending}
          onChange={e => { setQuestion(e.target.value); answer.reset(); }} />
        <Button size="icon" className="size-8 rounded-full" aria-label="查找答案" type="submit" disabled={pending || !question.trim()}>
          {pending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
        </Button>
      </form>
      <div aria-live="polite" className="space-y-2">
        {result?.generated && (
          <div className="space-y-2 px-1">
            <StreamingResponse
              text={result.answer}
              status="done"
              actions={false}
              citations={citationMap}
              onSelectCitation={(c) => setInspectedCitation(c, citationList)}
              className="text-sm leading-relaxed"
            />
            {unreferencedCitations.length > 0 && (
              <div className="flex flex-wrap items-center gap-1">
                {unreferencedCitations.map((ref) => (
                  <InlineCitationPill
                    key={ref.id}
                    citations={[ref]}
                    onSelect={(c) => setInspectedCitation(c, citationList)}
                  />
                ))}
              </div>
            )}
          </div>
        )}
        {result && !result.generated && result.citations.length > 0 && (
          <div className="space-y-2 px-1">
            {result.citations.map((hit, index) => {
              const ref = citationList[index];
              return (
                <p key={hit.source_id} className="whitespace-pre-wrap break-words leading-relaxed">
                  {hit.text}{" "}
                  {ref && (
                    <InlineCitationPill
                      citations={[ref]}
                      onSelect={(c) => setInspectedCitation(c, citationList)}
                    />
                  )}
                </p>
              );
            })}
          </div>
        )}
        {result && !result.generated && !result.citations.length && <p>{result.answer}</p>}
        {!!result?.skipped.length && <p className="break-all text-xs text-muted-foreground">未检索以下文件　{result.skipped.join("、")}</p>}
        {(busy.isError || spaces.isError || documents.isError || answer.isError) &&
          <p role="alert" className="text-destructive">操作失败，请检查资料权限或重试。</p>}
      </div>
    </div>
  );
}
