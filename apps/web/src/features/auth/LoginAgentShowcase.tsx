"use client";

import { BookOpen, Cpu, GitBranch, Wrench, type LucideIcon } from "lucide-react";
import React, { useRef, useState } from "react";

import { AnimatedBeam } from "@/components/ui/motion/animated-beam";
import { cn } from "@/lib/utils";

type ShowcaseNodeId = "model" | "knowledge" | "tools" | "workflow";

interface ShowcaseNode {
  id: ShowcaseNodeId;
  title: string;
  sublabel: string;
  caption: string;
  icon: LucideIcon;
}

const DEFAULT_CAPTION = "统一调度模型、知识、工具与自动化工作流";

const INPUT_NODES: readonly ShowcaseNode[] = [
  {
    id: "model",
    title: "模型",
    sublabel: "多模型路由",
    caption: "模型 · 按任务复杂度与上下文动态路由至最优模型",
    icon: Cpu,
  },
  {
    id: "knowledge",
    title: "知识库",
    sublabel: "检索与溯源",
    caption: "知识库 · 私有文档语义检索与可验证引用溯源",
    icon: BookOpen,
  },
];

const OUTPUT_NODES: readonly ShowcaseNode[] = [
  {
    id: "tools",
    title: "工具",
    sublabel: "受控连接器",
    caption: "工具 · 权限受控的外部能力与连接器执行",
    icon: Wrench,
  },
  {
    id: "workflow",
    title: "工作流",
    sublabel: "图谱编排",
    caption: "工作流 · 可观测、可分支复用的自动化节点图谱",
    icon: GitBranch,
  },
];

const CAPTION_BY_NODE: Record<ShowcaseNodeId, string> = {
  model: INPUT_NODES[0].caption,
  knowledge: INPUT_NODES[1].caption,
  tools: OUTPUT_NODES[0].caption,
  workflow: OUTPUT_NODES[1].caption,
};

function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={className}
    >
      <rect width="32" height="32" rx="8" fill="#171717" />
      <path
        d="M10 8h6.5a8 8 0 0 1 0 16H10V8Zm4 4v8h2.5a4 4 0 0 0 0-8H14Z"
        fill="#fafafa"
      />
    </svg>
  );
}

interface SatelliteNodeCardProps {
  node: ShowcaseNode;
  nodeRef: React.RefObject<HTMLButtonElement | null>;
  active: boolean;
  onHoverChange: (id: ShowcaseNodeId | null) => void;
  onFocusChange: (id: ShowcaseNodeId | null) => void;
}

function SatelliteNodeCard({
  node,
  nodeRef,
  active,
  onHoverChange,
  onFocusChange,
}: SatelliteNodeCardProps) {
  const Icon = node.icon;

  return (
    <button
      ref={nodeRef}
      type="button"
      onMouseEnter={() => onHoverChange(node.id)}
      onMouseLeave={() => onHoverChange(null)}
      onFocus={() => onFocusChange(node.id)}
      onBlur={() => onFocusChange(null)}
      className={cn(
        "group flex w-full cursor-pointer items-center gap-2.5 rounded-xl border bg-card px-3 py-2.5 text-left shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-colors duration-150 ease-out outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:shadow-[0_1px_2px_rgba(0,0,0,0.28)] xl:gap-3 xl:px-3.5 xl:py-3",
        active ? "border-foreground/30" : "border-border hover:border-foreground/25",
      )}
    >
      <span
        className={cn(
          "flex size-7 shrink-0 items-center justify-center rounded-lg border transition-colors duration-150 ease-out xl:size-8",
          active
            ? "border-foreground/20 bg-foreground text-background"
            : "border-border/80 bg-muted/60 text-muted-foreground group-hover:text-foreground",
        )}
      >
        <Icon className="size-3.5 xl:size-4" strokeWidth={1.75} aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px] font-medium leading-tight text-foreground">
          {node.title}
        </span>
        <span className="mt-0.5 block truncate text-[11px] leading-tight text-muted-foreground">
          {node.sublabel}
        </span>
      </span>
    </button>
  );
}

export function LoginAgentShowcase() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const coreRef = useRef<HTMLDivElement | null>(null);
  const modelRef = useRef<HTMLButtonElement | null>(null);
  const knowledgeRef = useRef<HTMLButtonElement | null>(null);
  const toolsRef = useRef<HTMLButtonElement | null>(null);
  const workflowRef = useRef<HTMLButtonElement | null>(null);

  const [hoveredNode, setHoveredNode] = useState<ShowcaseNodeId | null>(null);
  const [focusedNode, setFocusedNode] = useState<ShowcaseNodeId | null>(null);

  const activeNode = hoveredNode ?? focusedNode;
  const activeCaption = activeNode ? CAPTION_BY_NODE[activeNode] : DEFAULT_CAPTION;

  return (
    <aside
      aria-label="Deep Agent 协同架构"
      className="relative hidden flex-col justify-between overflow-hidden border-l border-border bg-[#F7F7F8] p-6 md:p-10 dark:bg-[#111214] lg:flex"
    >
      {/* Subtle architectural dot grid */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          backgroundImage:
            "radial-gradient(var(--wf-canvas-dot-base) 1.1px, transparent 1.1px)",
          backgroundSize: "24px 24px",
          maskImage:
            "radial-gradient(ellipse 84% 78% at 50% 50%, #000 52%, transparent 100%)",
          WebkitMaskImage:
            "radial-gradient(ellipse 84% 78% at 50% 50%, #000 52%, transparent 100%)",
        }}
      />

      {/* Top spacer matching left-column header height for horizontal alignment */}
      <div aria-hidden="true" className="relative z-10 h-8" />

      {/* Center Agent Core Collaboration Diagram */}
      <div className="relative z-10 flex flex-1 flex-col items-center justify-center">
        <div className="w-full max-w-[560px]">
          <div
            ref={containerRef}
            className="relative grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-x-6 py-4 xl:gap-x-10"
          >
            {/* Low-contrast, low-frequency architectural beams */}
            <AnimatedBeam
              containerRef={containerRef}
              fromRef={modelRef}
              toRef={coreRef}
              curvature={22}
              endYOffset={-14}
              pathWidth={1.15}
              duration={5.2}
              delay={0}
              repeatDelay={5.5}
              highlighted={activeNode === "model"}
            />
            <AnimatedBeam
              containerRef={containerRef}
              fromRef={knowledgeRef}
              toRef={coreRef}
              curvature={-22}
              endYOffset={14}
              pathWidth={1.15}
              duration={5.2}
              delay={2.2}
              repeatDelay={5.5}
              highlighted={activeNode === "knowledge"}
            />
            <AnimatedBeam
              containerRef={containerRef}
              fromRef={coreRef}
              toRef={toolsRef}
              curvature={22}
              startYOffset={-14}
              pathWidth={1.15}
              duration={5.2}
              delay={4.4}
              repeatDelay={5.5}
              highlighted={activeNode === "tools"}
            />
            <AnimatedBeam
              containerRef={containerRef}
              fromRef={coreRef}
              toRef={workflowRef}
              curvature={-22}
              startYOffset={14}
              pathWidth={1.15}
              duration={5.2}
              delay={6.6}
              repeatDelay={5.5}
              highlighted={activeNode === "workflow"}
            />

            {/* Left Column: Inputs to Core */}
            <div className="relative z-10 flex flex-col gap-12 xl:gap-14">
              <SatelliteNodeCard
                node={INPUT_NODES[0]}
                nodeRef={modelRef}
                active={activeNode === "model"}
                onHoverChange={setHoveredNode}
                onFocusChange={setFocusedNode}
              />
              <SatelliteNodeCard
                node={INPUT_NODES[1]}
                nodeRef={knowledgeRef}
                active={activeNode === "knowledge"}
                onHoverChange={setHoveredNode}
                onFocusChange={setFocusedNode}
              />
            </div>

            {/* Center Hub: Agent Core */}
            <div
              ref={coreRef}
              className="relative z-10 flex w-[136px] flex-col items-center justify-center rounded-xl border border-border bg-card px-4 py-5 text-center shadow-[0_1px_2px_rgba(0,0,0,0.04)] dark:shadow-[0_1px_2px_rgba(0,0,0,0.3)] xl:w-[152px]"
            >
              <div className="mb-2.5 flex size-9 items-center justify-center overflow-hidden rounded-lg ring-1 ring-black/5 dark:ring-white/15">
                <BrandMark className="size-9" />
              </div>
              <span className="text-[13px] font-semibold tracking-tight text-foreground">
                Agent Core
              </span>
              <span className="mt-1 text-[11px] leading-tight text-muted-foreground">
                调度与执行中枢
              </span>
            </div>

            {/* Right Column: Outputs / Execution from Core */}
            <div className="relative z-10 flex flex-col gap-12 xl:gap-14">
              <SatelliteNodeCard
                node={OUTPUT_NODES[0]}
                nodeRef={toolsRef}
                active={activeNode === "tools"}
                onHoverChange={setHoveredNode}
                onFocusChange={setFocusedNode}
              />
              <SatelliteNodeCard
                node={OUTPUT_NODES[1]}
                nodeRef={workflowRef}
                active={activeNode === "workflow"}
                onHoverChange={setHoveredNode}
                onFocusChange={setFocusedNode}
              />
            </div>
          </div>

          <p
            aria-live="polite"
            className="mt-8 min-h-5 text-center text-xs text-muted-foreground transition-colors duration-150 ease-out"
          >
            {activeCaption}
          </p>
        </div>
      </div>

      {/* Minimal footer line */}
      <footer className="relative z-10 flex h-8 items-center justify-center">
        <p className="text-[11px] tracking-wide text-muted-foreground/70">
          Explore · Execute · Converge · Evolve
        </p>
      </footer>
    </aside>
  );
}
