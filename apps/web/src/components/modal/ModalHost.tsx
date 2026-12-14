"use client";

/**
 * Programmatic ModalHost API (`AGENTS.md` Section 4).
 * All dialog/modal UIs are invoked via `modal.open(Component, props)` returning a Promise,
 * with centralized lifecycle, Escape handling, and accessibility semantics.
 */

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import React, { createContext, useCallback, useContext, useState } from "react";

export interface ModalComponentProps<TResult> {
  resolve: (value: TResult) => void;
  dismiss: () => void;
}

interface Confirmation {
  title: string;
  description: React.ReactNode;
  action: string;
  destructive?: boolean;
}

interface ActiveModalEntry {
  wide?: boolean;
  confirmation?: Confirmation;
  id: string;
  render?: (resolve: (val: unknown) => void, dismiss: () => void) => React.ReactNode;
  resolvePromise: (val: unknown) => void;
}

export interface ModalHostApi {
  open: <TProps extends object, TResult>(
    Component: React.ComponentType<TProps & ModalComponentProps<TResult>>,
    props: TProps,
    options?: { wide?: boolean },
  ) => Promise<TResult | null>;
  confirm: (options: Confirmation, signal?: AbortSignal) => Promise<boolean>;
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
    (Component, props, options) => {
      return new Promise((resolvePromise) => {
        const id = `modal_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const entry: ActiveModalEntry = {
          wide: options?.wide,
          id,
          resolvePromise: resolvePromise as (v: unknown) => void,
          render: (res, dis) => <Component {...props} resolve={res} dismiss={dis} />,
        };
        setStack((prev) => [...prev, entry]);
      });
    },
    [],
  );

  const confirm = useCallback<ModalHostApi["confirm"]>((confirmation, signal) => {
    if (signal?.aborted) return Promise.resolve(false);
    return new Promise<boolean>((resolve) => {
      const id = crypto.randomUUID();
      const dismiss = () => closeById(id, false);
      signal?.addEventListener("abort", dismiss, { once: true });
      const resolvePromise = (value: unknown) => {
        signal?.removeEventListener("abort", dismiss);
        resolve(value === true && !signal?.aborted);
      };
      setStack((prev) => [...prev, { id, confirmation, resolvePromise }]);
    });
  }, [closeById]);

  const closeAll = useCallback(() => {
    setStack((prev) => {
      prev.forEach((entry) => queueMicrotask(() => entry.resolvePromise(null)));
      return [];
    });
  }, []);

  return (
    <ModalHostContext.Provider value={{ open, confirm, closeAll }}>
      {children}
      {stack.map((entry) => entry.confirmation ? (
        <AlertDialog key={entry.id} open onOpenChange={(open) => { if (!open) closeById(entry.id, false); }}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>{entry.confirmation.title}</AlertDialogTitle>
              <AlertDialogDescription className="min-w-0 whitespace-pre-line [overflow-wrap:anywhere]">
                {entry.confirmation.description}
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel onClick={() => closeById(entry.id, false)}>取消</AlertDialogCancel>
              <AlertDialogAction
                variant={entry.confirmation.destructive ? "destructive" : "default"}
                onClick={() => closeById(entry.id, true)}
              >
                {entry.confirmation.action}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      ) : (
        <Dialog key={entry.id} open onOpenChange={(open) => { if (!open) closeById(entry.id, null); }}>
          <DialogContent className={`max-h-[90dvh] overflow-x-hidden overflow-y-auto rounded-2xl bg-[#ebebeb] p-5 dark:bg-popover ${entry.wide ? "sm:max-w-5xl" : "sm:max-w-lg"}`}>
            <DialogTitle className="sr-only">工作空间</DialogTitle>
            {entry.render?.(
              (val) => closeById(entry.id, val),
              () => closeById(entry.id, null),
            )}
          </DialogContent>
        </Dialog>
      ))}
    </ModalHostContext.Provider>
  );
}
