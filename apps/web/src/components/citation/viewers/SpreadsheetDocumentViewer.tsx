"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";

import { findRawMatchRange, parseSpreadsheetTarget } from "@/components/citation/viewers/highlightMatch";
import type { SpreadsheetPreview } from "@/lib/api";
import { cn } from "@/lib/utils";

function colLetter(index: number): string {
  let n = index + 1;
  let out = "";
  while (n > 0) {
    const rem = (n - 1) % 26;
    out = String.fromCharCode(65 + rem) + out;
    n = Math.floor((n - 1) / 26);
  }
  return out;
}

export function SpreadsheetDocumentViewer({
  data,
  highlightText,
  location,
  jumpNonce = 0,
}: {
  data: SpreadsheetPreview;
  highlightText?: string;
  location?: string;
  jumpNonce?: number;
}) {
  const target = useMemo(() => parseSpreadsheetTarget(location), [location]);
  const initialSheetIdx = useMemo(() => {
    if (target.sheet) {
      const idx = data.sheets.findIndex((s) => s.name === target.sheet);
      if (idx >= 0) return idx;
    }
    if (highlightText) {
      const idx = data.sheets.findIndex((s) =>
        s.rows.some((row) => findRawMatchRange(row.join(" "), highlightText) !== null),
      );
      if (idx >= 0) return idx;
    }
    return 0;
  }, [data.sheets, target.sheet, highlightText]);

  const [sheetIdx, setSheetIdx] = useState(initialSheetIdx);
  const highlightedRowRef = useRef<HTMLTableRowElement>(null);

  useEffect(() => {
    setSheetIdx(initialSheetIdx);
  }, [initialSheetIdx, jumpNonce]);

  const sheet = data.sheets[sheetIdx] ?? data.sheets[0];
  const matchedRowIndex = useMemo(() => {
    if (!sheet) return -1;
    if (target.row && (!target.sheet || target.sheet === sheet.name) && target.row <= sheet.rows.length) {
      return target.row - 1;
    }
    if (highlightText) {
      return sheet.rows.findIndex((row) => findRawMatchRange(row.join(" "), highlightText) !== null);
    }
    return -1;
  }, [sheet, target, highlightText]);

  useEffect(() => {
    requestAnimationFrame(() => {
      highlightedRowRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
    });
  }, [sheetIdx, matchedRowIndex, jumpNonce]);

  if (!sheet) {
    return <div className="p-6 text-center text-sm text-muted-foreground">空工作簿</div>;
  }

  const maxCols = Math.max(1, ...sheet.rows.map((r) => r.length));

  return (
    <div className="flex h-full min-h-0 flex-col">
      {data.sheets.length > 1 && (
        <div className="flex items-center gap-1 overflow-x-auto border-b border-border/60 px-3 py-1.5">
          {data.sheets.map((s, idx) => (
            <button
              key={s.name}
              type="button"
              onClick={() => setSheetIdx(idx)}
              className={cn(
                "shrink-0 rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                idx === sheetIdx ? "bg-foreground text-background" : "bg-muted text-muted-foreground hover:text-foreground",
              )}
            >
              {s.name}
            </button>
          ))}
        </div>
      )}
      <div className="flex-1 overflow-auto p-3">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="bg-muted/70 text-muted-foreground">
              <th className="sticky top-0 left-0 z-10 border border-border bg-muted px-2 py-1.5 text-center font-mono">
                #
              </th>
              {Array.from({ length: maxCols }, (_, c) => (
                <th key={c} className="sticky top-0 border border-border bg-muted px-2.5 py-1.5 font-mono font-medium">
                  {colLetter(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sheet.rows.map((row, rIdx) => {
              const highlighted = rIdx === matchedRowIndex;
              return (
                <tr
                  key={rIdx}
                  ref={highlighted ? highlightedRowRef : undefined}
                  data-citation-highlight={highlighted ? "true" : undefined}
                  className={cn(
                    highlighted ? "bg-amber-300/35 ring-1 ring-inset ring-amber-500/70 dark:bg-amber-400/20" : "hover:bg-muted/30",
                  )}
                >
                  <td className="border border-border bg-muted/40 px-2 py-1.5 text-center font-mono text-muted-foreground">
                    {rIdx + 1}
                  </td>
                  {Array.from({ length: maxCols }, (_, c) => (
                    <td key={c} className="border border-border px-2.5 py-1.5 align-top whitespace-pre-wrap">
                      {row[c] ?? ""}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
