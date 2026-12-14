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
}: {
  interaction: PendingInteraction | null;
  busy?: boolean;
  error?: string | null;
  onHumanInput: (values: Record<string, unknown>, secrets: Record<string, string>) => void;
}) {
  if (!interaction) return null;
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
