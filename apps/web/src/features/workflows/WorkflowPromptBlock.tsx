"use client";

import { Workflow, X } from "lucide-react";
import React from "react";

export const WORKFLOW_INTENT_PREFIX = "帮我创建一个自动化工作流：";
const WORKFLOW_INTENT_RE = /^(?:请)?(?:帮我)?创建(?:一个)?自动化工作流[：:]\s*/;

export function parseWorkflowPromptIntent(
  content: string,
): { isWorkflowIntent: true; body: string } | null {
  const trimmed = (content || "").trim();
  if (!trimmed || !WORKFLOW_INTENT_RE.test(trimmed)) return null;
  return {
    isWorkflowIntent: true,
    body: trimmed.replace(WORKFLOW_INTENT_RE, "").trim(),
  };
}

/**
 * Compact inline mode chip rendered INSIDE PromptBox when the user enters
 * "Create Automation Workflow" mode, replacing raw text-prefix injection.
 */
export function WorkflowComposeBanner({ onExit }: { onExit: () => void }) {
  return (
    <span
      data-testid="workflow-compose-mode"
      className="inline-flex shrink-0 items-center gap-1 rounded-full bg-indigo-500/12 py-0.5 pr-1.5 pl-2 text-xs font-medium text-indigo-600 dark:bg-indigo-400/18 dark:text-indigo-300"
    >
      <Workflow className="size-3.5 shrink-0" />
      <span className="whitespace-nowrap">工作流</span>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onExit();
        }}
        aria-label="退出自动化工作流模式"
        className="inline-flex size-4 cursor-pointer items-center justify-center rounded-full opacity-70 transition-opacity hover:opacity-100"
      >
        <X className="size-3" />
      </button>
    </span>
  );
}

/**
 * Dedicated Layer-1 user message block for workflow-creation prompts,
 * turning raw "帮我创建一个自动化工作流：..." messages into a clean visual card.
 */
export function WorkflowPromptBlock({
  body,
  children,
}: {
  body: string;
  children?: React.ReactNode;
}) {
  return (
    <div
      data-testid="workflow-prompt-block"
      className="w-full min-w-[200px] max-w-xl overflow-hidden rounded-[20px] border border-indigo-500/20 bg-white text-left text-neutral-900 shadow-2xs dark:border-indigo-400/20 dark:bg-[#252630] dark:text-neutral-100"
    >
      <div className="flex items-center gap-1.5 border-b border-indigo-500/10 bg-indigo-500/[0.06] px-3.5 py-1.5 text-xs font-medium text-indigo-600 dark:border-indigo-400/12 dark:bg-indigo-400/[0.08] dark:text-indigo-300">
        <Workflow className="size-3.5 shrink-0" />
        <span>创建工作流</span>
      </div>
      <div className="space-y-2 px-3.5 py-2.5 text-sm leading-relaxed">
        {children}
        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
          {body || "请帮我规划并创建一个自动化工作流。"}
        </p>
      </div>
    </div>
  );
}
