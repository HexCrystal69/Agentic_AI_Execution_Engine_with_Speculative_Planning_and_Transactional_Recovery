import "@testing-library/jest-dom/vitest";

// jsdom lacks ResizeObserver required by React Flow.
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

