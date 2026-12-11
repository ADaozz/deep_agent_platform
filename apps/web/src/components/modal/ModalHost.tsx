"use client";

/**
 * Programmatic ModalHost API (`AGENTS.md` Section 4).
 * All dialog/modal UIs are invoked via `modal.open(Component, props)` returning a Promise,
 * with centralized lifecycle, Escape handling, and accessibility semantics.
 */

import { X } from "lucide-react";
import React, { createContext, useCallback, useContext, useEffect, useState } from "react";

export interface ModalComponentProps<TResult> {
  resolve: (value: TResult) => void;
  dismiss: () => void;
}

interface ActiveModalEntry {
  id: string;
  render: (resolve: (val: unknown) => void, dismiss: () => void) => React.ReactNode;
  resolvePromise: (val: unknown) => void;
}

export interface ModalHostApi {
  open: <TProps extends object, TResult>(
    Component: React.ComponentType<TProps & ModalComponentProps<TResult>>,
    props: TProps,
  ) => Promise<TResult | null>;
  closeAll: () => void;
}

const ModalHostContext = createContext<ModalHostApi | null>(null);

export function useModalHost(): ModalHostApi {
  const ctx = useContext(ModalHostContext);
  if (!ctx) {
    throw new Error("useModalHost must be used within ModalHostProvider");
  }
  return ctx;
}

export function ModalHostProvider({ children }: { children: React.ReactNode }) {
  const [stack, setStack] = useState<ActiveModalEntry[]>([]);

  const closeById = useCallback((id: string, value: unknown) => {
    setStack((prev) => {
      const target = prev.find((m) => m.id === id);
      if (target) {
        queueMicrotask(() => target.resolvePromise(value));
      }
      return prev.filter((m) => m.id !== id);
    });
  }, []);

  const open = useCallback<ModalHostApi["open"]>(
    (Component, props) => {
      return new Promise((resolvePromise) => {
        const id = `modal_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const entry: ActiveModalEntry = {
          id,
          resolvePromise: resolvePromise as (v: unknown) => void,
          render: (res, dis) => <Component {...props} resolve={res} dismiss={dis} />,
        };
        setStack((prev) => [...prev, entry]);
      });
    },
    [],
  );

  const closeAll = useCallback(() => {
    setStack((prev) => {
      prev.forEach((entry) => queueMicrotask(() => entry.resolvePromise(null)));
      return [];
    });
  }, []);

  useEffect(() => {
    if (!stack.length) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        const top = stack[stack.length - 1];
        if (top) closeById(top.id, null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [stack, closeById]);

  return (
    <ModalHostContext.Provider value={{ open, closeAll }}>
      {children}
      {stack.map((entry) => (
        <div
          key={entry.id}
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-[2px]"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) closeById(entry.id, null);
          }}
        >
          <div className="relative w-full max-w-lg rounded-2xl border border-neutral-200 bg-white p-5 shadow-2xl ring-1 ring-black/[0.03] dark:border-neutral-800 dark:bg-neutral-950 dark:ring-white/[0.08]">
            <button
              type="button"
              aria-label="Close dialog"
              onClick={() => closeById(entry.id, null)}
              className="absolute top-3.5 right-3.5 flex size-7 items-center justify-center rounded-full text-neutral-500 transition-colors hover:bg-neutral-100 hover:text-neutral-900 dark:hover:bg-neutral-800 dark:hover:text-neutral-100"
            >
              <X className="size-4" />
            </button>
            {entry.render(
              (val) => closeById(entry.id, val),
              () => closeById(entry.id, null),
            )}
          </div>
        </div>
      ))}
    </ModalHostContext.Provider>
  );
}
