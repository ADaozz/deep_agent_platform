"use client";

import { Activity, ChevronRight, Loader2 } from "lucide-react";
import React, { useState } from "react";

import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Trace, TraceDescription, TraceIcon, TraceLine, TraceTitle } from "@/components/ui/trace";
import { type AuthSession, type RunTraceStep, fetchRunTrace } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useQuery } from "@tanstack/react-query";

export function RunTrace({
  session,
  runId,
  liveSteps,
  active = false,
}: {
  session: AuthSession;
  runId: string;
  liveSteps?: RunTraceStep[];
  active?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const live = liveSteps ?? [];
  const { data: fetched = [], isLoading } = useQuery({
    queryKey: ["run-trace", runId],
    queryFn: () => fetchRunTrace(session, runId),
    enabled: open && live.length === 0 && !active,
    staleTime: active ? 0 : 60_000,
  });
  const steps = live.length > 0 ? live : fetched;

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="flex w-fit items-center gap-1 rounded-md text-xs text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50">
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        执行过程{steps.length ? ` · ${steps.length} 步` : ""}
        {isLoading && <Loader2 className="size-3 animate-spin" />}
      </CollapsibleTrigger>
      <CollapsibleContent>
        {steps.length > 0 ? (
          <Trace className="mt-2">
            {steps.map((step) => (
              <TraceLine key={`${step.sequence}-${step.summary}`}>
                <TraceIcon>
                  <Activity />
                </TraceIcon>
                <TraceTitle>{step.summary}</TraceTitle>
                {step.phase && <TraceDescription>{step.phase}</TraceDescription>}
              </TraceLine>
            ))}
          </Trace>
        ) : (
          !isLoading && <p className="mt-2 text-xs text-muted-foreground">暂无执行摘要</p>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
