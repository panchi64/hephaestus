import { describe, expect, test } from "bun:test";
import { flush } from "solid-js";
import {
  resetViewportPersistence,
  useViewportPersistence,
} from "./persistence";
import { panelWidth, setPanelWidth, widenFor } from "./viewportWidth";

describe("viewport state written and read in one tick", () => {
  test("a patch is visible to the next read without a flush", () => {
    resetViewportPersistence();
    const { state, patch } = useViewportPersistence(() => "read-after-write");
    patch({ fullscreen: true });
    expect(state().fullscreen).toBe(true);
    patch({ fullscreen: false });
    expect(state().fullscreen).toBe(false);
    flush();
    expect(state().fullscreen).toBe(false);
  });

  test("the second of two widenings does not undo the first", () => {
    setPanelWidth(400);
    widenFor(["view"]);
    const first = panelWidth(["view"]);
    widenFor(["tasks"]);
    expect(panelWidth(["view"])).toBeGreaterThanOrEqual(first);
    flush();
  });
});
