"use client";

import { Check, Copy } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { copyTextToClipboard } from "@/lib/clipboard";
import { cn } from "@/lib/utils";

const COPIED_RESET_MS = 1600;

export function CopyMessageButton({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  const handleCopy = async () => {
    const ok = await copyTextToClipboard(text);
    if (!ok) return;
    setCopied(true);
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setCopied(false), COPIED_RESET_MS);
  };

  return (
    <button
      type="button"
      title={copied ? "已复制" : "复制消息"}
      aria-label={copied ? "已复制" : "复制消息"}
      onClick={() => void handleCopy()}
      className={cn(
        "inline-flex size-7 items-center justify-center rounded-[6px] text-muted-foreground transition-colors hover:bg-black/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:hover:bg-muted",
        className,
      )}
    >
      {copied ? <Check className="size-4" strokeWidth={1.5} /> : <Copy className="size-4" strokeWidth={1.5} />}
    </button>
  );
}
