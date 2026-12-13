"use client";

import { useQuery } from "@tanstack/react-query";
import React, { useMemo } from "react";

import { InlineCitationPill } from "@/components/citation/InlineCitationPill";
import {
  type CitationRef,
  evidenceToCitationRef,
  webLinkToCitationRef,
} from "@/components/citation/types";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { extractKnowledgeCitationKeys } from "@/features/knowledge/ChatKnowledge";
import { type AuthSession, knowledgeApi } from "@/lib/api";
import { extractWebSources } from "@/lib/citations";

export function AssistantMessageContent({
  session,
  runId,
  content,
  onSelectCitation,
}: {
  session: AuthSession | null;
  runId: string | null;
  content: string;
  onSelectCitation: (citation: CitationRef, siblings: CitationRef[]) => void;
}) {
  const inlineKeys = useMemo(() => extractKnowledgeCitationKeys(content), [content]);
  const webSources = useMemo(() => extractWebSources(content), [content]);

  const { data: knowledgeSources = [] } = useQuery({
    queryKey: ["knowledge-sources", session?.tenantId, session?.principalId, runId],
    queryFn: () => knowledgeApi(session!).sources(runId!),
    enabled: Boolean(session && runId && inlineKeys.size > 0),
    staleTime: 5 * 60_000,
  });

  const { citationMap, allSiblings, trailingWebCitations } = useMemo(() => {
    const map = new Map<string, CitationRef>();
    const ordered: CitationRef[] = [];

    for (const hit of knowledgeSources) {
      const ref = evidenceToCitationRef(hit, hit.key);
      map.set(hit.key, ref);
      if (inlineKeys.has(hit.key)) {
        ordered.push(ref);
      }
    }

    const trailingWeb: CitationRef[] = [];
    for (const ws of webSources) {
      const ref = webLinkToCitationRef(ws.url, ws.title, ws.snippet, ws.id);
      map.set(ws.url, ref);
      ordered.push(ref);
      // If it was a bare URL not inside Markdown link syntax, surface as a clean inline pill below.
      if (!content.includes(`](${ws.url})`)) {
        trailingWeb.push(ref);
      }
    }

    return { citationMap: map, allSiblings: ordered, trailingWebCitations: trailingWeb };
  }, [knowledgeSources, inlineKeys, webSources, content]);

  const handleSelect = (citation: CitationRef) => {
    onSelectCitation(citation, allSiblings.length ? allSiblings : [citation]);
  };

  return (
    <>
      <StreamingResponse
        text={content}
        status="done"
        actions={false}
        citations={citationMap}
        onSelectCitation={handleSelect}
      />
      {trailingWebCitations.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 pt-0.5">
          {trailingWebCitations.map((ref) => (
            <InlineCitationPill key={ref.id} citations={[ref]} onSelect={handleSelect} />
          ))}
        </div>
      )}
    </>
  );
}
