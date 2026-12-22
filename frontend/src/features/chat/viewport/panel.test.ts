import { describe, expect, test } from "bun:test";
import {
  CLOSED_PANEL,
  pinBelow,
  resizeBelow,
  selectTab,
  unpin,
  visiblePanel,
  type PanelState,
} from "./panel";
import type { SurfaceId } from "./surfaces";

const ALL: SurfaceId[] = ["tasks", "agents", "diff", "view"];
const open = (tab: SurfaceId, below?: SurfaceId): PanelState => ({
  open: true,
  tab,
  below: below ? { surface: below, ratio: 0.4 } : null,
});

describe("what an open panel draws", () => {
  test("nothing while it is shut, or while no view has content", () => {
    expect(visiblePanel({ ...open("diff"), open: false }, ALL)).toBeNull();
    expect(visiblePanel(open("diff"), [])).toBeNull();
  });

  test("the first view when none is remembered or the remembered one is empty", () => {
    expect(visiblePanel({ ...CLOSED_PANEL, open: true }, ALL)?.tab).toBe(
      "tasks",
    );
    expect(visiblePanel(open("diff"), ["agents", "view"])?.tab).toBe("agents");
  });

  test("a view that empties comes back when it has something again", () => {
    const panel = open("diff");
    expect(visiblePanel(panel, ["view"])?.tab).toBe("view");
    expect(visiblePanel(panel, ALL)?.tab).toBe("diff");
  });

  test("a pinned view left alone takes the whole panel", () => {
    expect(visiblePanel(open("diff", "agents"), ["agents"])).toEqual({
      tab: "agents",
      below: null,
    });
  });

  test("a panel too short for two draws the one last worked in", () => {
    const panel = open("diff", "agents");
    const alone = (focused: SurfaceId | null) =>
      visiblePanel(panel, ALL, { focused });
    expect(alone("agents")).toEqual({ tab: "agents", below: null });
    expect(alone("diff")).toEqual({ tab: "diff", below: null });
    expect(alone(null)).toEqual({ tab: "diff", below: null });
  });
});

describe("changing it", () => {
  test("opening a view replaces the selected one and never adds a second", () => {
    expect(selectTab(open("diff"), "view")).toEqual(open("view"));
    expect(selectTab(CLOSED_PANEL, "view")).toEqual(open("view"));
  });

  test("a pinned view stays where it is when its own tab is picked", () => {
    expect(selectTab(open("diff", "agents"), "agents")).toEqual(
      open("diff", "agents"),
    );
    expect(selectTab(open("diff", "agents"), "view")).toEqual(
      open("view", "agents"),
    );
  });

  test("pinning the selected view puts another above it", () => {
    expect(pinBelow(open("diff"), "diff", "tasks")).toEqual(
      open("tasks", "diff"),
    );
    expect(pinBelow(open("diff"), "agents", "tasks")).toEqual(
      open("diff", "agents"),
    );
  });

  test("a lone view can't be pinned below nothing", () => {
    expect(pinBelow(open("diff"), "diff", undefined)).toEqual(open("diff"));
  });

  test("the divider is held where both views stay readable", () => {
    const panel = open("diff", "agents");
    expect(resizeBelow(panel, 0.99).below?.ratio).toBe(0.8);
    expect(resizeBelow(panel, 0).below?.ratio).toBe(0.2);
    expect(unpin(panel)).toEqual(open("diff"));
  });
});
