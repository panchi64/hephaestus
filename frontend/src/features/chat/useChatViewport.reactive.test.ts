import { afterEach, beforeEach, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import type { ViewSnapshotRef } from "./model";
import { useChatViewport, type ViewportSource } from "./useChatViewport";
import { resetViewportPersistence } from "./viewport/persistence";

const real = {
  localStorage: globalThis.localStorage,
  window: globalThis.window,
};

beforeEach(() => {
  const stored = new Map<string, string>();
  Object.assign(globalThis, {
    localStorage: {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: (k: string, v: string) => stored.set(k, v),
      removeItem: (k: string) => stored.delete(k),
    },
    window: {
      matchMedia: () => ({
        matches: true,
        addEventListener: () => {},
        removeEventListener: () => {},
      }),
    },
  });
  resetViewportPersistence();
});

afterEach(() => {
  Object.assign(globalThis, real);
});

const version = (id: string): ViewSnapshotRef => ({
  snapshotId: id,
  createdAt: "2026-12-22T09:00:00Z",
  filesChanged: 1,
  summary: "",
  preview: null,
});

function open(thread: string) {
  const [snapshots, setSnapshots] = createSignal<ViewSnapshotRef[]>([]);
  const [browsing, setBrowsing] = createSignal(false);
  const nothing = () => {};
  const source: ViewportSource = {
    messages: [],
    sending: () => true,
    snapshots,
    tasks: () => [],
    plan: () => null,
    branch: () => null,
    changes: () => null,
    refetchChanges: nothing,
    subagents: () => [],
    refetchSubagents: nothing,
    browser: {
      active: browsing,
      startedByAgent: browsing,
      available: browsing,
      opened: nothing,
      gone: nothing,
      ended: nothing,
    },
    toggleSnapshotKeeper: () => Promise.resolve(),
    speaker: () => "Talos",
  };
  const { panel, dispose } = createRoot((end) => ({
    panel: useChatViewport(() => thread, source),
    dispose: end,
  }));
  flush();
  return { panel, setSnapshots, setBrowsing, dispose };
}

test("the first view of a run opens the panel once, so closing it is respected", () => {
  const { panel, setSnapshots, dispose } = open("opens");
  expect(panel.shown()).toBe(false);

  setSnapshots([version("one")]);
  flush();
  expect(panel.visible()?.tab).toBe("view");
  expect(panel.unseenCount()).toBe(0);

  panel.close();
  flush();
  setSnapshots([version("one"), version("two")]);
  flush();
  expect(panel.shown()).toBe(false);
  expect(panel.unseenCount()).toBe(1);
  dispose();
});

test("a view arriving beside an open one is marked until it is looked at", () => {
  const { panel, setSnapshots, setBrowsing, dispose } = open("marks");
  setSnapshots([version("one")]);
  flush();
  setBrowsing(true);
  flush();
  expect(panel.visible()?.tab).toBe("view");
  expect(panel.arrived("browser")).toBe(true);

  panel.showSurface("browser");
  flush();
  expect(panel.visible()?.tab).toBe("browser");
  expect(panel.arrived("browser")).toBe(false);
  dispose();
});
