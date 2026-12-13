"use client";

import { LocateFixed } from "lucide-react";
import React, { useEffect, useMemo, useRef } from "react";

import { findRawMatchRange } from "@/components/citation/viewers/highlightMatch";

export function TextDocumentViewer({
  text,
  highlightText,
}: {
  text: string;
  highlightText?: string;
}) {
  const markRef = useRef<HTMLElement>(null);
  const match = useMemo(() => findRawMatchRange(text, highlightText), [text, highlightText]);

  useEffect(() => {
    markRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }, [match]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      {match && (
        <div className="flex items-center justify-end border-b border-border/60 px-3 py-1.5 text-xs text-muted-foreground">
          <button
            type="button"
            onClick={() => markRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" })}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] hover:bg-muted hover:text-foreground"
          >
            <LocateFixed className="size-3" /> 定位引用处
          </button>
        </div>
      )}
      <div className="flex-1 overflow-auto bg-neutral-50/70 p-4 dark:bg-neutral-900/40">
        <div className="mx-auto rounded-xl border border-border/70 bg-white p-5 text-[13px] leading-7 text-neutral-800 shadow-xs dark:bg-neutral-950 dark:text-neutral-200">
          <div className="whitespace-pre-wrap break-words font-sans">
            {match ? (
              <>
                {text.slice(0, match[0])}
                <mark
                  ref={markRef}
                  data-citation-highlight="true"
                  className="rounded-xs bg-amber-300/50 px-0.5 text-inherit ring-1 ring-amber-500/70 dark:bg-amber-400/35"
                >
                  {text.slice(match[0], match[1])}
                </mark>
                {text.slice(match[1])}
              </>
            ) : (
              text
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
