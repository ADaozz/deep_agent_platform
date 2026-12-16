"use client";

import { Background, BackgroundVariant, useStore } from "@xyflow/react";
import React, { memo, useEffect, useId, useRef } from "react";

interface WorkflowCanvasBackgroundProps {
  /** Container wrapping ReactFlow; receives CSS custom properties directly via rAF without React re-renders. */
  containerRef: React.RefObject<HTMLDivElement | null>;
}

/**
 * Dual-layer fine dot grid with pointer-driven radial highlight.
 * Both layers are native React Flow `<Background />` SVGs with distinct pattern IDs,
 * so zoom & pan stay pixel-locked while only the discrete dots brighten near the cursor.
 */
export const WorkflowCanvasBackground = memo(function WorkflowCanvasBackground({
  containerRef,
}: WorkflowCanvasBackgroundProps) {
  const rawId = useId();
  const safeId = rawId.replace(/[^a-zA-Z0-9_-]/g, "");
  const zoom = useStore((state) => Math.round((state.transform[2] || 1) * 20) / 20);
  // Soften dot matrix cleanly in overview/far-view so background never competes with nodes or edges.
  const effectiveGap = zoom < 0.45 ? 24 : 12;
  const effectiveSize = zoom < 1 ? Math.min(2.6, 1.15 / Math.max(zoom, 0.45)) : 1.15;
  const baseOpacity = zoom < 0.45 ? 0.35 : zoom < 0.62 ? 0.55 : 1;
  const rafRef = useRef<number | null>(null);
  const pendingRef = useRef<{ x: number; y: number; active: boolean } | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const getHighlightEl = () => el.querySelector<SVGSVGElement>(".workflow-grid-highlight");
    let wasActive = false;

    const flush = () => {
      rafRef.current = null;
      const next = pendingRef.current;
      const targetEl = getHighlightEl();
      if (!next || !targetEl) return;
      if (next.active) {
        targetEl.style.setProperty("--wf-pointer-x", `${next.x}px`);
        targetEl.style.setProperty("--wf-pointer-y", `${next.y}px`);
        if (!wasActive) {
          targetEl.style.setProperty("--wf-pointer-active", "1");
          wasActive = true;
        }
      } else if (wasActive) {
        targetEl.style.setProperty("--wf-pointer-active", "0");
        wasActive = false;
      }
    };

    const schedule = () => {
      if (rafRef.current !== null) return;
      rafRef.current = window.requestAnimationFrame(flush);
    };

    const handlePointerMove = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      // Avoid background mask thrashing while dragging nodes/canvas or hovering overlay panels
      if (event.buttons !== 0 || target?.closest("[data-wf-canvas-overlay], .react-flow__node")) {
        if (wasActive) {
          pendingRef.current = { x: 0, y: 0, active: false };
          schedule();
        }
        return;
      }
      if (!Number.isFinite(event.clientX) || !Number.isFinite(event.clientY)) return;
      const rect = el.getBoundingClientRect();
      pendingRef.current = {
        x: Math.round((event.clientX - rect.left) * 10) / 10,
        y: Math.round((event.clientY - rect.top) * 10) / 10,
        active: true,
      };
      schedule();
    };

    const handlePointerLeave = () => {
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      pendingRef.current = null;
      const targetEl = getHighlightEl();
      if (targetEl && wasActive) {
        targetEl.style.setProperty("--wf-pointer-active", "0");
      }
      wasActive = false;
    };

    el.addEventListener("pointermove", handlePointerMove, { passive: true });
    el.addEventListener("pointerdown", handlePointerLeave, { passive: true });
    el.addEventListener("pointerleave", handlePointerLeave, { passive: true });
    el.addEventListener("pointercancel", handlePointerLeave, { passive: true });

    return () => {
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      el.removeEventListener("pointermove", handlePointerMove);
      el.removeEventListener("pointerdown", handlePointerLeave);
      el.removeEventListener("pointerleave", handlePointerLeave);
      el.removeEventListener("pointercancel", handlePointerLeave);
      const targetEl = getHighlightEl();
      if (targetEl) {
        targetEl.style.removeProperty("--wf-pointer-x");
        targetEl.style.removeProperty("--wf-pointer-y");
        targetEl.style.removeProperty("--wf-pointer-active");
      }
    };
  }, [containerRef]);

  return (
    <>
      <Background
        id={`${safeId}-base`}
        variant={BackgroundVariant.Dots}
        gap={effectiveGap}
        size={effectiveSize}
        bgColor="transparent"
        color="var(--wf-canvas-dot-base)"
        className="workflow-grid-base"
        style={{ pointerEvents: "none", opacity: baseOpacity }}
      />
      <Background
        id={`${safeId}-highlight`}
        variant={BackgroundVariant.Dots}
        gap={effectiveGap}
        size={effectiveSize}
        bgColor="transparent"
        color="var(--wf-canvas-dot-highlight)"
        className="workflow-grid-highlight"
        style={{ pointerEvents: "none" }}
      />
    </>
  );
});
