"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { AttentionItem } from "@/lib/api";

const COOLDOWN_MS = 3000;
const MOTION_DURATION_MS = 950;
const BADGE_POP_MS = 280;

function itemDedupKey(item: AttentionItem): string {
  return item.dedup_key || item.id || item.item_id;
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Controls the 3-layer trigger alert motion strictly for NEW blocking events:
 * - Skips initial hydration / page refresh / workspace restore (no spurious ring on load)
 * - Skips duplicate events, resolutions, normal messages, and completions
 * - Enforces a 3s cooldown window while badge count updates immediately
 * - Defers animation cleanly while user is actively dragging the floating trigger
 */
export function useNotificationMotion({
  items,
  identityKey,
  isDragging,
}: {
  items: readonly AttentionItem[];
  identityKey: string | null;
  isDragging: boolean;
}) {
  const [motionKey, setMotionKey] = useState(0);
  const [isAlerting, setIsAlerting] = useState(false);
  const [badgePopKey, setBadgePopKey] = useState(0);

  const hydratedIdentityRef = useRef<string | null>(null);
  const seenKeysRef = useRef<Set<string>>(new Set());
  const lastAlertAtRef = useRef<number>(0);
  const prevCountRef = useRef<number>(0);
  const pendingAfterDragRef = useRef<boolean>(false);
  const alertTimerRef = useRef<number | null>(null);

  const fireMotion = useCallback(() => {
    if (prefersReducedMotion()) return;
    lastAlertAtRef.current = Date.now();
    setMotionKey((k) => k + 1);
    setIsAlerting(true);
    if (alertTimerRef.current !== null && typeof window !== "undefined") {
      window.clearTimeout(alertTimerRef.current);
    }
    if (typeof window !== "undefined") {
      alertTimerRef.current = window.setTimeout(() => {
        setIsAlerting(false);
        alertTimerRef.current = null;
      }, MOTION_DURATION_MS);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (alertTimerRef.current !== null && typeof window !== "undefined") {
        window.clearTimeout(alertTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!isDragging && pendingAfterDragRef.current) {
      pendingAfterDragRef.current = false;
      const now = Date.now();
      if (now - lastAlertAtRef.current >= COOLDOWN_MS) {
        fireMotion();
      }
    }
  }, [fireMotion, isDragging]);

  useEffect(() => {
    const currentKeys = new Set(items.map(itemDedupKey));
    const currentCount = currentKeys.size;

    // Reset hydration baseline cleanly on initial load or account/space switch -> never ring on load
    if (hydratedIdentityRef.current !== identityKey) {
      hydratedIdentityRef.current = identityKey;
      seenKeysRef.current = currentKeys;
      prevCountRef.current = currentCount;
      pendingAfterDragRef.current = false;
      return;
    }

    let hasTrulyNewBlock = false;
    for (const key of currentKeys) {
      if (!seenKeysRef.current.has(key)) {
        hasTrulyNewBlock = true;
        break;
      }
    }
    seenKeysRef.current = currentKeys;

    if (currentCount !== prevCountRef.current) {
      if (currentCount > prevCountRef.current && !prefersReducedMotion()) {
        setBadgePopKey((k) => k + 1);
      }
      prevCountRef.current = currentCount;
    }

    if (!hasTrulyNewBlock || currentCount === 0) return;

    if (isDragging) {
      pendingAfterDragRef.current = true;
      return;
    }

    const now = Date.now();
    if (now - lastAlertAtRef.current >= COOLDOWN_MS) {
      fireMotion();
    }
  }, [fireMotion, identityKey, isDragging, items]);

  return {
    motionKey,
    badgePopKey,
    isAlerting,
    badgePopDurationMs: BADGE_POP_MS,
  };
}
