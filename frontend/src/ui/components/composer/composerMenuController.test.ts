import { describe, expect, test } from "bun:test";
import { createRoot, createSignal } from "solid-js";
import { createComposerMenuController } from "./composerMenuController";
import type { ComposerMenuItem } from "./ComposerMenu";
import type { PickMode } from "./types";

const ROW = { id: "cmd-compact", label: "compact" } as ComposerMenuItem;

function harness() {
  const picks: PickMode[] = [];
  const [text, setText] = createSignal("/comp");
  const field = {
    value: "/comp",
    selectionStart: 5,
    getBoundingClientRect: () => ({ top: 0, left: 0, width: 0, height: 0 }),
    focus: () => {},
    setSelectionRange: () => {},
  } as unknown as HTMLTextAreaElement;
  const ctl = createComposerMenuController({
    menu: () => ({
      groups: () => [{ id: "g", label: "Commands", items: [ROW] }],
      onQuery: () => {},
      onPick: (_item, how) => {
        picks.push(how);
        return how === "complete" ? "compact" : null;
      },
    }),
    field: () => field,
    text,
    setText,
    suspended: () => false,
  });
  ctl.sync();
  // Solid's server build, which tests load, runs no effects, so the cursor is set here.
  ctl.setActiveId(ROW.id);
  return { ctl, picks, text };
}

function key(name: string): KeyboardEvent {
  return { key: name, preventDefault: () => {} } as KeyboardEvent;
}

describe("the slash menu's keys", () => {
  test("Tab completes the token and never acts", () => {
    createRoot((dispose) => {
      const { ctl, picks, text } = harness();
      expect(ctl.onKey(key("Tab"), false)).toBe(true);
      expect(picks).toEqual(["complete"]);
      expect(text()).toBe("/compact ");
      dispose();
    });
  });

  test("Enter picks the row", () => {
    createRoot((dispose) => {
      const { ctl, picks, text } = harness();
      expect(ctl.onKey(key("Enter"), false)).toBe(true);
      expect(picks).toEqual(["pick"]);
      expect(text()).toBe("");
      dispose();
    });
  });
});
