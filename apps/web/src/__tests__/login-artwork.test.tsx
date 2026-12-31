import { fireEvent, render } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { LoginArtwork } from "@/features/auth/LoginArtwork";
import * as lineArt from "@/features/auth/loginLineArt";

describe("LoginArtwork", () => {
  it("keeps the desktop illustration out of the reading and tab order", () => {
    const { container } = render(<LoginArtwork />);
    const aside = container.querySelector("aside");
    expect(aside).toHaveAttribute("aria-hidden", "true");
    expect(aside).toHaveClass("hidden", "lg:block");
    expect(aside?.textContent).toBe("");
    expect(aside?.querySelector("canvas")?.tabIndex).toBe(-1);
    expect(aside?.querySelector("button, a, [tabindex]")).toBeNull();
  });

  it("animates only when visible and motion is allowed", () => {
    vi.useFakeTimers({ toFake: ["performance", "requestAnimationFrame", "cancelAnimationFrame"] });
    const matchMedia = window.matchMedia;
    const motion = Object.assign(new EventTarget(), { matches: true });
    window.matchMedia = () => motion as MediaQueryList;
    const Observer = window.ResizeObserver;
    let resize!: (width: number) => void;
    window.ResizeObserver = class extends Observer {
      constructor(callback: ResizeObserverCallback) {
        super(callback);
        resize = (width) => callback([{ contentRect: new DOMRect(0, 0, width, 800) } as ResizeObserverEntry], this);
      }
    };
    const drawLoginLines = vi.spyOn(lineArt, "drawLoginLines");
    const context: Partial<CanvasRenderingContext2D> = {
      clearRect() {}, setTransform() {}, beginPath() {}, moveTo() {}, quadraticCurveTo() {}, closePath() {},
      stroke: vi.fn(),
    };
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as CanvasRenderingContext2D);
    vi.stubGlobal("devicePixelRatio", 3);
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    try {
      const { container, unmount } = render(<LoginArtwork />);
      const canvas = container.querySelector("canvas")!;
      resize(600);
      vi.advanceTimersByTime(200);
      expect(canvas.width).toBe(1200);
      expect(drawLoginLines).toHaveBeenCalledTimes(1);
      expect(context.stroke).toHaveBeenCalled();
      expect(drawLoginLines).toHaveBeenCalledWith(
        expect.anything(), 600, 800, 0, expect.objectContaining({ strength: 0 }),
      );

      motion.matches = false;
      motion.dispatchEvent(new Event("change"));
      const move = new MouseEvent("pointermove", { clientX: 130, clientY: 240 });
      fireEvent(canvas, Object.assign(move, { pointerType: "mouse" }));
      vi.advanceTimersByTime(1000);
      expect(drawLoginLines.mock.lastCall?.[3]).toBeCloseTo((2 * Math.PI) / 26, 1);
      expect(drawLoginLines.mock.lastCall?.[4]).toMatchObject({ x: 130, y: 240 });
      expect(drawLoginLines.mock.lastCall?.[4].strength).toBeGreaterThan(0.9);
      fireEvent.pointerLeave(canvas);
      vi.advanceTimersByTime(1000);
      expect(drawLoginLines.mock.lastCall?.[4].strength).toBeLessThan(0.1);

      resize(0);
      expect(vi.getTimerCount()).toBe(0);
      resize(600);
      expect(vi.getTimerCount()).toBe(1);
      hidden.mockReturnValue(true);
      document.dispatchEvent(new Event("visibilitychange"));
      expect(vi.getTimerCount()).toBe(0);
      hidden.mockReturnValue(false);
      document.dispatchEvent(new Event("visibilitychange"));
      expect(vi.getTimerCount()).toBe(1);
      unmount();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      window.ResizeObserver = Observer;
      window.matchMedia = matchMedia;
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
      vi.useRealTimers();
    }
  });
});
