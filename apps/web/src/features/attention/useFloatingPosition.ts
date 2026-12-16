"use client";

import { useLayoutEffect, useState } from "react";
import { TRIGGER_SIZE, VIEWPORT_SAFE_MARGIN } from "./useDraggableAnchor";

export interface FloatingPositionResult {
  mode: "popover" | "bottom-sheet";
  top?: number;
  left?: number;
  width: number;
  maxHeight: number;
  transformOrigin: string;
}

const DEFAULT_PANEL_WIDTH = 380;
const MIN_PANEL_WIDTH = 300;
const MAX_PANEL_WIDTH = 480;
const PANEL_GAP = 12;
const NARROW_VIEWPORT_BREAKPOINT = 540;

/**
 * Dynamic floating anchor layout computing offset, flip, shift, available max-height,
 * dynamic transform-origin pointing at trigger center, and narrow bottom-sheet fallback.
 */
export function computeFloatingPosition({
  triggerX,
  triggerY,
  viewportWidth,
  viewportHeight,
  measuredWidth,
  measuredHeight,
}: {
  triggerX: number;
  triggerY: number;
  viewportWidth: number;
  viewportHeight: number;
  measuredWidth?: number;
  measuredHeight?: number;
}): FloatingPositionResult {
  if (viewportWidth > 0 && viewportWidth < NARROW_VIEWPORT_BREAKPOINT) {
    return {
      mode: "bottom-sheet",
      width: viewportWidth,
      maxHeight: Math.round(viewportHeight * 0.78),
      transformOrigin: "50% 100%",
    };
  }

  const maxAllowedHeight = Math.max(
    220,
    Math.min(Math.round(viewportHeight * 0.75), viewportHeight - VIEWPORT_SAFE_MARGIN * 2),
  );
  const availWidth = Math.max(MIN_PANEL_WIDTH, viewportWidth - VIEWPORT_SAFE_MARGIN * 2);
  const panelWidth = Math.min(
    MAX_PANEL_WIDTH,
    availWidth,
    Math.max(MIN_PANEL_WIDTH, measuredWidth || DEFAULT_PANEL_WIDTH),
  );
  const estHeight = Math.min(maxAllowedHeight, measuredHeight && measuredHeight > 0 ? measuredHeight : 360);

  const triggerCenterX = triggerX + TRIGGER_SIZE / 2;
  const triggerCenterY = triggerY + TRIGGER_SIZE / 2;

  const spaceAbove = triggerY - VIEWPORT_SAFE_MARGIN - PANEL_GAP;
  const spaceBelow = viewportHeight - (triggerY + TRIGGER_SIZE) - VIEWPORT_SAFE_MARGIN - PANEL_GAP;

  // Vertical placement: prefer side with sufficient height, or larger space
  let placeAbove = triggerCenterY > viewportHeight / 2;
  if (placeAbove && spaceAbove < estHeight && spaceBelow > spaceAbove) {
    placeAbove = false;
  } else if (!placeAbove && spaceBelow < estHeight && spaceAbove > spaceBelow) {
    placeAbove = true;
  }

  const sideMaxHeight = Math.max(220, Math.min(maxAllowedHeight, placeAbove ? spaceAbove : spaceBelow));
  const usedHeight = Math.min(estHeight, sideMaxHeight);

  let top = placeAbove
    ? triggerY - PANEL_GAP - usedHeight
    : triggerY + TRIGGER_SIZE + PANEL_GAP;
  top = Math.min(
    Math.max(VIEWPORT_SAFE_MARGIN, top),
    Math.max(VIEWPORT_SAFE_MARGIN, viewportHeight - VIEWPORT_SAFE_MARGIN - usedHeight),
  );

  // Horizontal alignment: hug trigger edge inward so the panel never overflows viewport bounds
  const preferLeftAlign = triggerCenterX < viewportWidth / 2;
  let left = preferLeftAlign
    ? triggerX
    : triggerX + TRIGGER_SIZE - panelWidth;
  left = Math.min(
    Math.max(VIEWPORT_SAFE_MARGIN, left),
    Math.max(VIEWPORT_SAFE_MARGIN, viewportWidth - VIEWPORT_SAFE_MARGIN - panelWidth),
  );

  const originX = Math.round(Math.min(panelWidth, Math.max(0, triggerCenterX - left)));
  const originY = Math.round(placeAbove ? usedHeight : 0);

  return {
    mode: "popover",
    top: Math.round(top),
    left: Math.round(left),
    width: Math.round(panelWidth),
    maxHeight: Math.round(sideMaxHeight),
    transformOrigin: `${originX}px ${originY}px`,
  };
}

export function useFloatingPosition({
  isOpen,
  triggerX,
  triggerY,
  viewportWidth,
  viewportHeight,
  panelRef,
}: {
  isOpen: boolean;
  triggerX: number;
  triggerY: number;
  viewportWidth: number;
  viewportHeight: number;
  panelRef: React.RefObject<HTMLDivElement | null>;
}): FloatingPositionResult {
  const [size, setSize] = useState<{ w: number; h: number }>({ w: DEFAULT_PANEL_WIDTH, h: 360 });

  useLayoutEffect(() => {
    const el = panelRef.current;
    if (!isOpen || !el) return;
    const measure = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 || rect.height > 0) {
        setSize((prev) =>
          Math.abs(prev.w - rect.width) > 2 || Math.abs(prev.h - rect.height) > 2
            ? { w: rect.width, h: rect.height }
            : prev,
        );
      }
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [isOpen, panelRef]);

  return computeFloatingPosition({
    triggerX,
    triggerY,
    viewportWidth,
    viewportHeight,
    measuredWidth: size.w,
    measuredHeight: size.h,
  });
}
