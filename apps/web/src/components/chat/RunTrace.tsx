"use client";

import { Activity, ChevronRight, Sparkles } from "lucide-react";
import React, { useMemo, useState } from "react";

import { AiStatusIcon, type AiStatusState } from "@/components/ui/ai-status";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";
import { type AuthSession, type RunTraceItem, fetchRunTrace } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useQuery } from "@tanstack/react-query";

function mapPhaseToIconState(phase: string): AiStatusState {
  if (phase === "searching") return "researching";
  if (phase === "writing") return "writing";
  if (phase === "reading" || phase === "executing" || phase === "subagents") return "analyzing";
  return "thinking";
}

export function RunTrace({
  session,
  runId,
  liveItems,
  active = false,
}: {
  session: AuthSession;
  runId: string;
  liveItems?: RunTraceItem[];
  active?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const live = liveItems ?? [];
  const { data: fetched = [] } = useQuery({
    queryKey: ["run-trace", runId],
    queryFn: () => fetchRunTrace(session, runId),
    enabled: !active && live.length === 0,
    staleTime: 5 * 60_000,
  });

  const items = useMemo(() => {
    const source = live.length > 0 ? live : fetched;
    return source.filter((item) =>
      item.kind === "thinking" ? item.active || item.text.trim().length > 0 : item.summary.trim().length > 0,
    );
  }, [live, fetched]);

  if (items.length === 0) {
    return null;
  }

  const stepCount = items.filter((item) => item.kind === "step").length;

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="flex w-fit items-center gap-1 rounded-md text-xs text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50">
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        执行过程{stepCount > 0 ? ` · ${stepCount} 步` : ""}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="mt-2 ml-1.5 border-l border-border/70 pl-3.5">
          <Trace className="gap-2">
            {items.map((item) =>
              item.kind === "thinking" ? (
                <TraceCollapsible key={`thinking-${item.round}-${item.sequence}`} defaultOpen={false}>
                  <TraceCollapsibleTrigger hideChevron>
                    <TraceLine status={item.active ? "running" : undefined} className="text-xs">
                      <TraceIcon>
                        {item.active ? (
                          <AiStatusIcon state="thinking" />
                        ) : (
                          <Sparkles className="size-3.5" />
                        )}
                      </TraceIcon>
                      <TraceTitle>{item.active ? "正在思考" : "思考过程"}</TraceTitle>
                    </TraceLine>
                  </TraceCollapsibleTrigger>
                  <TraceCollapsibleContent>
                    <div className="whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">
                      {item.text}
                    </div>
                  </TraceCollapsibleContent>
                </TraceCollapsible>
              ) : (
                <TraceLine
                  key={`step-${item.sequence}-${item.summary}`}
                  status={item.active ? "running" : undefined}
                  className="text-xs"
                >
                  <TraceIcon>
                    {item.active ? (
                      <AiStatusIcon state={mapPhaseToIconState(item.phase)} />
                    ) : (
                      <Activity className="size-3.5" />
                    )}
                  </TraceIcon>
                  <TraceTitle>{item.summary}</TraceTitle>
                </TraceLine>
              ),
            )}
          </Trace>
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
