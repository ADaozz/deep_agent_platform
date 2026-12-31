"use client";

import { BookOpen, Cpu, GitBranch, Wrench } from "lucide-react";
import React, { useRef, useState } from "react";

import { AnimatedBeam } from "@/components/ui/motion/animated-beam";
import { cn } from "@/lib/utils";

const NODES = [
  { id: "model", title: "模型", icon: Cpu, caption: "根据任务和上下文选择合适的模型" },
  { id: "knowledge", title: "知识库", icon: BookOpen, caption: "检索授权文档，追溯引用来源" },
  { id: "tools", title: "工具", icon: Wrench, caption: "通过已授权的连接器处理业务" },
  { id: "workflow", title: "工作流", icon: GitBranch, caption: "将重复的业务步骤编排为可复用的流程" },
] as const;

type ShowcaseNode = (typeof NODES)[number];

function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className="size-15 text-foreground xl:size-17">
      <rect width="32" height="32" rx="8" fill="currentColor" />
      <path
        d="M10 8h6.5a8 8 0 0 1 0 16H10V8Zm4 4v8h2.5a4 4 0 0 0 0-8H14Z"
        fill="var(--background)"
      />
    </svg>
  );
}

export function LoginAgentShowcase() {
  const containerRef = useRef<HTMLDivElement>(null);
  const coreRef = useRef<HTMLDivElement>(null);
  const nodeRefs = {
    model: useRef<HTMLButtonElement>(null),
    knowledge: useRef<HTMLButtonElement>(null),
    tools: useRef<HTMLButtonElement>(null),
    workflow: useRef<HTMLButtonElement>(null),
  };
  const [hoveredNode, setHoveredNode] = useState<ShowcaseNode | null>(null);
  const [focusedNode, setFocusedNode] = useState<ShowcaseNode | null>(null);
  const activeNode = hoveredNode ?? focusedNode;

  return (
    <aside
      aria-label="Deep Agent 协同架构"
      className="relative hidden flex-col justify-between overflow-hidden border-l border-border bg-[#F7F7F8] p-6 md:p-10 dark:bg-[#111214] lg:flex"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-65"
        style={{
          backgroundImage: "radial-gradient(var(--wf-canvas-dot-base) 1.1px, transparent 1.1px)",
          backgroundSize: "24px 24px",
          maskImage: "radial-gradient(ellipse 84% 78% at 50% 50%, #000 52%, transparent 100%)",
        }}
      />
      <div aria-hidden="true" className="h-8" />

      <div className="relative flex flex-1 items-center justify-center">
        <div className="w-full max-w-[524px] text-center">
          <div
            ref={containerRef}
            className="relative isolate grid grid-flow-col grid-rows-2 justify-between gap-y-28 py-6 xl:gap-y-33"
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-1/2 grid size-42 -translate-1/2 place-items-center rounded-full border border-dashed border-foreground/15 xl:size-48"
            >
              <div className="size-28 rounded-full border border-foreground/10 xl:size-32" />
            </div>

            {NODES.map((node, index) => {
              const Icon = node.icon;
              const active = node === activeNode;
              const upper = index % 2 === 0;
              return (
                <React.Fragment key={node.id}>
                  <AnimatedBeam
                    containerRef={containerRef}
                    fromRef={nodeRefs[node.id]}
                    toRef={coreRef}
                    startXOffset={index < 2 ? 34 : -34}
                    endYOffset={upper ? -9 : 9}
                    curvature={upper ? 40 : -40}
                    duration={5.2}
                    delay={index * 2.2}
                    repeatDelay={5.5}
                    highlighted={active}
                  />
                  <button
                    type="button"
                    ref={nodeRefs[node.id]}
                    onMouseEnter={() => setHoveredNode(node)}
                    onMouseLeave={() => setHoveredNode(null)}
                    onFocus={() => setFocusedNode(node)}
                    onBlur={() => setFocusedNode(null)}
                    className={cn(
                      "relative flex h-11 w-25 cursor-pointer items-center justify-center gap-2 rounded-full border text-sm font-medium shadow-sm transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background motion-reduce:transition-none xl:h-12 xl:w-28 xl:gap-2.5",
                      active
                        ? "border-foreground bg-foreground text-background"
                        : "border-foreground/10 bg-card text-foreground",
                    )}
                  >
                    <Icon className="size-[18px] opacity-80" strokeWidth={1.75} aria-hidden="true" />
                    {node.title}
                  </button>
                </React.Fragment>
              );
            })}

            <div
              ref={coreRef}
              className="absolute top-1/2 left-1/2 -translate-1/2 rounded-[24px] bg-card p-2 shadow-[0_4px_6px_-4px_#16162314,0_14px_28px_-12px_#16162330] ring-1 ring-foreground/10 xl:rounded-[26px] xl:p-2.5"
            >
              <BrandMark />
            </div>
          </div>

          <h2 className="mt-5 text-xl font-semibold tracking-tight">Agent Core</h2>
          <p aria-live="polite" className="mt-2 text-sm leading-6 text-muted-foreground">
            {activeNode?.caption ?? "统一调度模型、知识、工具与工作流"}
          </p>
        </div>
      </div>

      <footer className="relative flex h-8 items-center justify-center">
        <p className="text-[11px] tracking-wide text-muted-foreground/70">
          Explore · Execute · Converge · Evolve
        </p>
      </footer>
    </aside>
  );
}
