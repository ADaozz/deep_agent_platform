"use client";

import React, { useEffect, useRef } from "react";

import { drawLoginLines, LINE_ART_PERIOD_MS } from "./loginLineArt";

const FRAME_MS = 1000 / 30;

export function LoginArtwork() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const pointer = { x: 0, y: 0, strength: 0 };
    const target = { ...pointer };
    let bounds: DOMRectReadOnly | undefined;
    let frame = 0;
    let elapsed = 0;

    const move = (event: PointerEvent) => {
      if (event.pointerType !== "mouse" || motion.matches) return;
      target.x = event.offsetX;
      target.y = event.offsetY;
      target.strength = 1;
      if (pointer.strength < 0.001) {
        pointer.x = target.x;
        pointer.y = target.y;
      }
    };

    const leave = () => {
      target.strength = 0;
    };

    const sync = () => {
      cancelAnimationFrame(frame);
      pointer.strength = target.strength = 0;
      if (document.hidden || !bounds?.width || !bounds.height) return;
      const { width, height } = bounds;

      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const scale = Math.min(window.devicePixelRatio, 2);
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      ctx.setTransform(scale, 0, 0, scale, 0, 0);

      const paint = () => {
        ctx.clearRect(0, 0, width, height);
        const phase = ((elapsed % LINE_ART_PERIOD_MS) / LINE_ART_PERIOD_MS) * 2 * Math.PI;
        drawLoginLines(ctx, width, height, phase, pointer);
      };
      paint();
      if (motion.matches) return;

      const start = performance.now() - elapsed;
      const animate = (now: number) => {
        frame = requestAnimationFrame(animate);
        const time = now - start;
        if (Math.floor(time / FRAME_MS) <= Math.floor(elapsed / FRAME_MS)) return;
        const delta = time - elapsed;
        elapsed = time;
        const follow = 1 - Math.exp(-delta / 120);
        pointer.x += (target.x - pointer.x) * follow;
        pointer.y += (target.y - pointer.y) * follow;
        pointer.strength += (target.strength - pointer.strength) * (1 - Math.exp(-delta / 240));
        paint();
      };
      frame = requestAnimationFrame(animate);
    };

    const observer = new ResizeObserver(([entry]) => {
      bounds = entry.contentRect;
      sync();
    });
    observer.observe(canvas);
    document.addEventListener("visibilitychange", sync);
    motion.addEventListener("change", sync);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerleave", leave);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      motion.removeEventListener("change", sync);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerleave", leave);
    };
  }, []);

  return (
    <aside
      aria-hidden="true"
      className="relative hidden overflow-hidden border-l border-border bg-[#f7f7f8] lg:block dark:bg-[#111214]"
    >
      <canvas ref={canvasRef} className="absolute inset-0 size-full dark:opacity-80 dark:invert" />
    </aside>
  );
}
