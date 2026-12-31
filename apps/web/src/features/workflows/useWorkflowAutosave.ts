import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { WorkflowDSL } from "@/lib/api";

export function useWorkflowAutosave(
  draft: WorkflowDSL | null,
  save: (value: WorkflowDSL) => Promise<void>,
  opts?: { flushOnUnmount?: boolean },
) {
  const flushOnUnmount = opts?.flushOnUnmount ?? true;
  const pending = useRef(draft);
  const persist = useRef(save);
  const inFlight = useRef<Promise<boolean> | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useLayoutEffect(() => {
    persist.current = save;
  });
  useLayoutEffect(() => {
    pending.current = draft;
    setError(null);
  }, [draft]);

  const flush = useCallback((): Promise<boolean> => {
    if (inFlight.current) return inFlight.current;
    if (!pending.current) return Promise.resolve(true);
    setSaving(true);
    setError(null);
    inFlight.current = Promise.resolve().then(async () => {
      try {
        while (pending.current) {
          const snapshot = pending.current;
          try {
            await persist.current(snapshot);
          } catch (err) {
            // Draft updates replace the whole DSL. A superseded failure must
            // never suppress the next draft already waiting in this queue.
            if (pending.current !== snapshot) continue;
            setError(err instanceof Error ? err.message || "保存失败" : "保存失败");
            return false;
          }
          if (pending.current === snapshot) pending.current = null;
        }
        return true;
      } finally {
        inFlight.current = null;
        setSaving(false);
      }
    });
    return inFlight.current;
  }, []);

  useEffect(() => {
    if (!draft || error) return;
    const timer = window.setTimeout(flush, 550);
    return () => window.clearTimeout(timer);
  }, [draft, error, flush]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (pending.current) {
        event.preventDefault();
        event.returnValue = true;
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      if (flushOnUnmount) {
        void flush();
      }
    };
  }, [flush, flushOnUnmount]);
  return { saving, error, flush };
}
