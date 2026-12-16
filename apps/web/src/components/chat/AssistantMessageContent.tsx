"use client";

import { useQuery } from "@tanstack/react-query";
import React, { useMemo } from "react";

import { CitationFooterBar } from "@/components/citation/CitationFooterBar";
import {
  type CitationRef,
  assignAnswerCitationNumbers,
  evidenceToCitationRef,
  webLinkToCitationRef,
} from "@/components/citation/types";
import { StreamingResponse } from "@/components/ui/streaming-response";
import { extractKnowledgeCitationKeys } from "@/features/knowledge/ChatKnowledge";
import { type AuthSession, knowledgeApi } from "@/lib/api";
import { extractWebSources } from "@/lib/citations";

export const AssistantMessageContent = React.memo(function AssistantMessageContent({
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

  const { citationMap, orderedCitations } = useMemo(() => {
    const rawMap = new Map<string, CitationRef>();

    for (const hit of knowledgeSources) {
      const ref = evidenceToCitationRef(hit, hit.key);
      rawMap.set(hit.key, ref);
    }

    const bareWebRefs: CitationRef[] = [];
    for (const ws of webSources) {
      const ref = webLinkToCitationRef(ws.url, ws.title, ws.snippet, ws.id);
      rawMap.set(ws.url, ref);
      if (!content.includes(`](${ws.url})`)) {
        bareWebRefs.push(ref);
      }
    }

    return assignAnswerCitationNumbers(content, rawMap, bareWebRefs);
  }, [knowledgeSources, webSources, content]);

  const handleSelect = (citation: CitationRef) => {
    onSelectCitation(citation, orderedCitations.length ? orderedCitations : [citation]);
  };

  return (
    <div className="space-y-1.5">
      <StreamingResponse
        text={content}
        status="done"
        actions={false}
        citations={citationMap}
        onSelectCitation={handleSelect}
      />
      <CitationFooterBar citations={orderedCitations} onSelect={handleSelect} />
    </div>
  );
});
