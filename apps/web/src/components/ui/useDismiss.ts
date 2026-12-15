"use client";

import { useEffect } from "react";

type Boundary = string | React.RefObject<HTMLElement | null> | ((target: Element) => boolean);

/** Dismiss a transient menu on Escape or when the pointer leaves its owning elements. */
export function useDismiss(active: boolean, boundary: Boundary, dismiss: () => void) {
  useEffect(() => {
    if (!active) return;
    const onMouse = (event: MouseEvent) => {
      const target = event.target;
      if (target instanceof Element && (typeof boundary === "string" ? target.closest(boundary)
        : typeof boundary === "function" ? boundary(target) : boundary.current?.contains(target))) return;
      dismiss();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing) dismiss();
    };
    document.addEventListener("mousedown", onMouse);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onMouse);
      document.removeEventListener("keydown", onKey);
    };
  }, [active, boundary, dismiss]);
}
