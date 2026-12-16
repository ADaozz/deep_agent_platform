"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React, { useEffect, useState } from "react";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ThemeProvider } from "@/lib/theme";

const SCROLL_IDLE_MS = 750;

/**
 * Tracks active scroll containers passively so the macOS-style minimal scrollbar
 * fades in during scrolling and auto-fades out smoothly once idle and unhovered.
 */
function useGlobalScrollbarActivity() {
  useEffect(() => {
    const timers = new WeakMap<HTMLElement, number>();
    const onScroll = (event: Event) => {
      const raw = event.target;
      const el = raw === document ? document.documentElement : raw instanceof HTMLElement ? raw : null;
      if (!el) return;
      if (el.getAttribute("data-scrolling") !== "true") {
        el.setAttribute("data-scrolling", "true");
      }
      const prev = timers.get(el);
      if (prev !== undefined) window.clearTimeout(prev);
      timers.set(
        el,
        window.setTimeout(() => {
          el.removeAttribute("data-scrolling");
          timers.delete(el);
        }, SCROLL_IDLE_MS),
      );
    };
    document.addEventListener("scroll", onScroll, { capture: true, passive: true });
    return () => {
      document.removeEventListener("scroll", onScroll, true);
    };
  }, []);
}

export function Providers({ children }: { children: React.ReactNode }) {
  useGlobalScrollbarActivity();

  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { staleTime: 10_000, retry: 1 },
        },
      }),
  );

  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delay={250}>
          <ModalHostProvider>{children}</ModalHostProvider>
        </TooltipProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
