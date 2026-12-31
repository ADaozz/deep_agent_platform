"use client";

import { Check } from "lucide-react";
import React from "react";

import { HumanInputInteraction } from "@/components/interaction/HumanInputInteraction";
import type { PendingInteraction } from "@/lib/api";

export function InteractionHost({
  interaction,
  busy = false,
  error,
  onHumanInput,
  onOpenConnectors,
  onRetryConnector,
}: {
  interaction: PendingInteraction | null;
  onOpenConnectors?: () => void;
  onRetryConnector?: () => void;
  busy?: boolean;
  error?: string | null;
  onHumanInput: (values: Record<string, unknown>, secrets: Record<string, string>) => void;
}) {
  if (!interaction) return null;
  if (interaction.kind === "connector_auth") {
    return (
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border p-3 text-xs">
        <span className="mr-auto text-muted-foreground">等待连接器授权</span>
        {onOpenConnectors && <button type="button" onClick={onOpenConnectors} disabled={busy}
          className="cursor-pointer rounded-full border px-3 py-1.5 hover:bg-muted disabled:opacity-50">
          打开连接器
        </button>}
        {onRetryConnector && <button type="button" onClick={onRetryConnector} disabled={busy}
          className="cursor-pointer rounded-full bg-foreground px-3 py-1.5 text-background disabled:opacity-50">
          授权后重试
        </button>}
      </div>
    );
  }
  return (
    <HumanInputInteraction
      prompt={interaction.prompt ?? {}}
      busy={busy}
      error={error}
      onSubmit={(values, secrets) => onHumanInput(values, secrets)}
    />
  );
}

export function InteractionReceipt({ text }: { text: string }) {
  return (
    <p className="flex items-center gap-1.5 px-1 text-xs text-muted-foreground" role="status">
      <Check className="size-3.5 text-emerald-600 dark:text-emerald-400" />
      {text}
    </p>
  );
}
