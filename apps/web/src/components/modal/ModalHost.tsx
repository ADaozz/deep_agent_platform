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
import React, { createContext, useCallback, useContext, useLayoutEffect, useMemo, useState } from "react";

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

interface ModalOptions {
  wide?: boolean;
  canvas?: boolean;
  confirmation?: Confirmation;
  render?: (resolve: (val: unknown) => void, dismiss: () => void) => React.ReactNode;
}

export interface ModalHostApi {
  open: <TProps extends object, TResult>(
    Component: React.ComponentType<TProps & ModalComponentProps<TResult>>,
    props: TProps,
    options?: { wide?: boolean; canvas?: boolean; signal?: AbortSignal },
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

export function useOptionalModalHost(): ModalHostApi | null {
  return useContext(ModalHostContext);
}

type Pending<P> = P & { id: number; resolvePromise: (value: unknown) => void };

function createQueue<P extends object>(publish: (entries: Pending<P>[]) => void) {
  const pending = new Map<number, Pending<P>>();
  let nextId = 0;
  let active = true;

  function closeById(id: number, value: unknown) {
    const entry = pending.get(id);
    if (!entry) return;
    pending.delete(id);
    publish([...pending.values()]);
    entry.resolvePromise(value);
  }

  function closeAll() {
    if (!pending.size) return;
    for (const entry of pending.values()) entry.resolvePromise(null);
    pending.clear();
    if (active) publish([]);
  }

  function enqueue<T>(entry: P, signal?: AbortSignal) {
    if (!active || signal?.aborted) return Promise.resolve(null);
    return new Promise<T | null>((resolve) => {
      const id = ++nextId;
      const dismiss = () => closeById(id, null);
      signal?.addEventListener("abort", dismiss, { once: true });
      pending.set(id, {
        ...entry, id,
        resolvePromise(value) {
          signal?.removeEventListener("abort", dismiss);
          resolve(value as T | null);
        },
      });
      publish([...pending.values()]);
    });
  }

  return {
    enqueue, closeAll, closeById,
    mount() {
      if (!active) publish([...pending.values()]);
      active = true;
      return () => { active = false; closeAll(); };
    },
  };
}

function useQueue<P extends object>() {
  const [stack, setStack] = useState<Pending<P>[]>([]);
  const [queue] = useState(() => createQueue<P>(setStack));
  useLayoutEffect(queue.mount, [queue]);
  return { stack, queue };
}

/** A single dialog backed by live parent data, such as navigation or a file preview. */
export function useDialog<P = void, R = void>() {
  const { stack, queue } = useQueue<{ params: P }>();
  const open = useCallback((params: P, signal?: AbortSignal) => {
    if (signal?.aborted) return Promise.resolve(null);
    queue.closeAll();
    return queue.enqueue<R>({ params }, signal);
  }, [queue]);
  const current = stack[0];
  const resolve = useCallback((value: R | null) => {
    if (current) queue.closeById(current.id, value);
  }, [current, queue]);
  const dismiss = useCallback(() => resolve(null), [resolve]);
  return { isOpen: !!current, params: current?.params, open, resolve, dismiss, reset: queue.closeAll };
}

export function useDialogState() {
  const { isOpen, open, reset } = useDialog();
  const setOpen = useCallback((next: boolean) => {
    if (next) void open();
    else reset();
  }, [open, reset]);
  return [isOpen, setOpen] as const;
}

export function ModalHostProvider({ children }: { children: React.ReactNode }) {
  const { stack, queue: { enqueue, closeById, closeAll } } = useQueue<ModalOptions>();
  const api = useMemo<ModalHostApi>(() => ({
    open: (Component, props, options) => enqueue({
      wide: options?.wide,
      canvas: options?.canvas,
      render: (resolve, dismiss) => <Component {...props} resolve={resolve} dismiss={dismiss} />,
    }, options?.signal),
    confirm: async (confirmation, signal) => (await enqueue<boolean>({ confirmation }, signal)) === true,
    closeAll,
  }), [enqueue, closeAll]);

  return (
    <ModalHostContext.Provider value={api}>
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
          <DialogContent
            showCloseButton={!entry.canvas}
            className={
              entry.canvas
                ? "h-[100dvh] max-h-[100dvh] w-screen max-w-none gap-0 overflow-hidden rounded-none border-0 bg-background p-0 shadow-2xl ring-1 ring-border/80 md:h-[92dvh] md:max-h-[92dvh] md:w-[min(96vw,1600px)] md:max-w-none md:rounded-2xl"
                : `max-h-[90dvh] overflow-x-hidden overflow-y-auto rounded-2xl bg-[#ebebeb] p-4 sm:p-5 dark:bg-popover ${entry.wide ? "sm:max-w-[min(64rem,calc(100%-2rem))]" : "sm:max-w-[min(32rem,calc(100%-2rem))]"}`
            }
          >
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
