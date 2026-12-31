"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { PersistedAnchor } from "./attentionStore";

export const TRIGGER_SIZE = 48;
export const VIEWPORT_SAFE_MARGIN = 16;

function clamp(v: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, v));
}

export function anchorToCoords(
  anchor: PersistedAnchor,
  vw: number,
  vh: number,
  bottomInset = VIEWPORT_SAFE_MARGIN,
): { x: number; y: number } {
  const x = anchor.edge === "left" ? VIEWPORT_SAFE_MARGIN : Math.max(VIEWPORT_SAFE_MARGIN, vw - TRIGGER_SIZE - VIEWPORT_SAFE_MARGIN);
  const maxY = Math.max(VIEWPORT_SAFE_MARGIN, vh - TRIGGER_SIZE - bottomInset);
  const y = clamp(Math.round(anchor.yRatio * vh - TRIGGER_SIZE / 2), VIEWPORT_SAFE_MARGIN, maxY);
  return { x, y };
}

/**
 * Draggable orb controller with edge snapping, resize clamping, and outer-only transform isolation
 * so inner RareUI shake/ring/bell animations never conflict with pointer drag translations.
 */
export function useDraggableAnchor({
  anchor,
  bottomInset = VIEWPORT_SAFE_MARGIN,
  onCommitAnchor,
  onClickTrigger,
}: {
  anchor: PersistedAnchor;
  bottomInset?: number;
  onCommitAnchor: (next: PersistedAnchor) => void;
  onClickTrigger: () => void;
}) {
  const [viewport, setViewport] = useState<{ w: number; h: number }>(() =>
    typeof window === "undefined"
      ? { w: 1280, h: 800 }
      : { w: window.innerWidth, h: window.innerHeight },
  );
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const suppressClickRef = useRef(false);

  const dragRef = useRef<{
    pointerId: number;
    startClientX: number;
    startClientY: number;
    originX: number;
    originY: number;
    moved: boolean;
  } | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const update = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);

  const restingCoords = anchorToCoords(anchor, viewport.w, viewport.h, bottomInset);
  const coords = dragPos ?? restingCoords;

  const onPointerDown = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => {
      if (e.button !== 0) return;
      const cur = anchorToCoords(anchor, window.innerWidth, window.innerHeight, bottomInset);
      dragRef.current = {
        pointerId: e.pointerId,
        startClientX: e.clientX,
        startClientY: e.clientY,
        originX: cur.x,
        originY: cur.y,
        moved: false,
      };
      e.currentTarget.setPointerCapture?.(e.pointerId);
    },
    [anchor, bottomInset],
  );

  const onPointerMove = useCallback((e: React.PointerEvent<HTMLButtonElement>) => {
    const st = dragRef.current;
    if (!st || st.pointerId !== e.pointerId) return;
    const dx = e.clientX - st.startClientX;
    const dy = e.clientY - st.startClientY;
    if (!st.moved && Math.hypot(dx, dy) < 5) return;
    st.moved = true;
    setIsDragging(true);
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    setDragPos({
      x: clamp(st.originX + dx, VIEWPORT_SAFE_MARGIN, Math.max(VIEWPORT_SAFE_MARGIN, vw - TRIGGER_SIZE - VIEWPORT_SAFE_MARGIN)),
      y: clamp(st.originY + dy, VIEWPORT_SAFE_MARGIN, Math.max(VIEWPORT_SAFE_MARGIN, vh - TRIGGER_SIZE - bottomInset)),
    });
  }, [bottomInset]);

  const finishDrag = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>, cancelled = false) => {
      const st = dragRef.current;
      if (!st || st.pointerId !== e.pointerId) return;
      dragRef.current = null;
      e.currentTarget.releasePointerCapture?.(e.pointerId);
      if (!st.moved) {
        setIsDragging(false);
        setDragPos(null);
        return;
      }
      suppressClickRef.current = true;
      window.setTimeout(() => {
        suppressClickRef.current = false;
      }, 80);
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const finalX = clamp(
        st.originX + (e.clientX - st.startClientX),
        VIEWPORT_SAFE_MARGIN,
        Math.max(VIEWPORT_SAFE_MARGIN, vw - TRIGGER_SIZE - VIEWPORT_SAFE_MARGIN),
      );
      const finalY = clamp(
        st.originY + (e.clientY - st.startClientY),
        VIEWPORT_SAFE_MARGIN,
        Math.max(VIEWPORT_SAFE_MARGIN, vh - TRIGGER_SIZE - bottomInset),
      );
      const centerX = finalX + TRIGGER_SIZE / 2;
      const centerY = finalY + TRIGGER_SIZE / 2;
      const edge: "left" | "right" = centerX < vw / 2 ? "left" : "right";
      const yRatio = clamp(centerY / Math.max(1, vh), 0.06, 0.94);
      setIsDragging(false);
      setDragPos(null);
      if (!cancelled) onCommitAnchor({ edge, yRatio });
    },
    [bottomInset, onCommitAnchor],
  );

  const onClick = useCallback(() => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    onClickTrigger();
  }, [onClickTrigger]);

  return {
    coords,
    viewport,
    isDragging,
    handlers: {
      onClick,
      onPointerDown,
      onPointerMove,
      onPointerUp: (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e, false),
      onPointerCancel: (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e, true),
    },
  };
}
