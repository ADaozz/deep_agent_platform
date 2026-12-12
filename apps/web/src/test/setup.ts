/// <reference types="vitest/jsdom" />
import "@testing-library/jest-dom/vitest";

// Minimal ResizeObserver polyfill for react-use-measure inside jsdom
class MockResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

if (typeof window !== "undefined" && !("ResizeObserver" in window)) {
  Object.defineProperty(window, "ResizeObserver", {
    writable: true,
    value: MockResizeObserver,
  });
}

if (typeof window !== "undefined" && !window.matchMedia) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

// cmdk calls scrollIntoView when it moves the active option; jsdom does not implement it.
if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

// Node 26 defines an unavailable localStorage getter without a storage file.
// Always use this test environment's own origin-scoped storage.
Object.defineProperty(window, "localStorage", { configurable: true, value: jsdom.window.localStorage });
