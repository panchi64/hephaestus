/** The side panel's stored state, through the real hook. `localStorage` doesn't exist under
 *  `bun test`, so it is stubbed before the module, which reads it on import. */

import { describe, expect, test } from "bun:test";

const store = new Map<string, string>();
(globalThis as { localStorage?: unknown }).localStorage = {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => void store.set(key, value),
  removeItem: (key: string) => void store.delete(key),
};

const { useViewportPersistence, resetViewportPersistence } =
  await import("./persistence");

const V5 = "heph.chat.viewer.v5";
const V4 = "heph.chat.viewer.v4";

const read = (id: string) => useViewportPersistence(() => id).state();
const patch = (id: string) => useViewportPersistence(() => id).patch;

function seed(entries: Record<string, unknown>): void {
  store.clear();
  for (const [key, value] of Object.entries(entries))
    store.set(key, JSON.stringify(value));
  resetViewportPersistence();
}

const leaf = (surface: string) => ({ kind: "leaf", surface });

describe("from v4, which tiled views", () => {
  const tiled = {
    strips: ["tasks"],
    panels: {
      kind: "split",
      dir: "col",
      ratio: 0.5,
      a: leaf("view"),
      b: leaf("diff"),
    },
  };

  test("the view being worked in becomes the tab, and the rest carries over", () => {
    const view = { pinnedKey: "s-7", activeTab: "code" };
    seed({
      [V4]: {
        c1: {
          layout: tiled,
          focused: "diff",
          fullscreen: true,
          fontStep: 2,
          softWrap: false,
          surfaces: { view },
          seen: { view: "s-9" },
        },
      },
    });
    const state = read("c1");
    expect(state.panel).toEqual({ open: true, tab: "diff", below: null });
    expect(state.fullscreen).toBe(true);
    expect(state.fontStep).toBe(2);
    expect(state.softWrap).toBe(false);
    expect(state.surfaces.view).toEqual({
      pinnedKey: "s-7",
      activeTab: "code",
    });
    expect(state.seen.view).toBe("s-9");
  });

  test("with nothing focused, the first panel wins over a strip above it", () => {
    seed({ [V4]: { c1: { layout: tiled } } });
    expect(read("c1").panel.tab).toBe("view");
    seed({ [V4]: { c1: { layout: { strips: ["tasks"], panels: null } } } });
    expect(read("c1").panel.tab).toBe("tasks");
  });

  test("a tabbed stack gives its front tab", () => {
    const stack = {
      kind: "stack",
      surfaces: ["view", "agents"],
      active: "agents",
    };
    seed({ [V4]: { c1: { layout: { strips: [], panels: stack } } } });
    expect(read("c1").panel.tab).toBe("agents");
  });

  test("a shut panel stays shut and remembers where it was", () => {
    seed({
      [V4]: {
        c1: { layout: null, lastLayout: { strips: [], panels: leaf("diff") } },
      },
    });
    expect(read("c1").panel).toEqual({ open: false, tab: "diff", below: null });
  });

  test("the old record is never rewritten, so a rollback loses nothing", () => {
    seed({ [V4]: { c1: { layout: tiled } } });
    const before = store.get(V4);
    read("c1");
    expect(store.has(V5)).toBe(false);
    patch("c1")({ fontStep: 1 });
    expect(store.get(V4)).toBe(before);
    expect(read("c1").panel.tab).toBe("view");
  });
});

describe("reading a record back", () => {
  test("what was written survives the round trip", () => {
    seed({});
    const panel = {
      open: true,
      tab: "diff",
      below: { surface: "agents", ratio: 0.3 },
    } as const;
    patch("c1")({ panel, fullscreen: true });
    resetViewportPersistence();
    expect(read("c1").panel).toEqual(panel);
    expect(read("c1").fullscreen).toBe(true);
  });

  test("a thread with no record gets the defaults", () => {
    seed({});
    expect(read("new")).toEqual({
      panel: { open: false, tab: null, below: null },
      focused: null,
      fullscreen: false,
      fontStep: 0,
      softWrap: true,
      surfaces: {},
      seen: {},
    });
  });

  test("a hand-edited or outdated record is repaired field by field", () => {
    seed({
      [V5]: {
        c1: {
          panel: {
            open: "yes",
            tab: "ghost",
            below: { surface: "diff", ratio: 9 },
          },
          focused: "ghost",
          fontStep: "big",
          surfaces: { view: { pinnedKey: 7, activeTab: "sideways" } },
          seen: { ghost: "k", view: 3 },
        },
        c2: "nonsense",
      },
    });
    const state = read("c1");
    expect(state.panel).toEqual({
      open: false,
      tab: null,
      below: { surface: "diff", ratio: 0.8 },
    });
    expect(state.focused).toBeNull();
    expect(state.fontStep).toBe(0);
    expect(state.surfaces.view).toEqual({
      pinnedKey: null,
      activeTab: "preview",
    });
    expect(state.seen).toEqual({});
    expect(read("c2").panel.open).toBe(false);
  });
});
