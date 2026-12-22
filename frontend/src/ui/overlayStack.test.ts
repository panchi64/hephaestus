import { describe, expect, test } from "bun:test";
import {
  createOverlayStack,
  isSubmitKey,
  type OverlayEntry,
} from "./overlayStack";
import { step } from "./tabOrder";

function press(key: string, more: Partial<KeyboardEvent> = {}): KeyboardEvent {
  const e = {
    key,
    target: null,
    defaultPrevented: false,
    preventDefault() {
      e.defaultPrevented = true;
    },
    ...more,
  };
  return e as unknown as KeyboardEvent;
}

function overlay(name: string, log: string[], dialog = true): OverlayEntry {
  return {
    dialog,
    root: () => undefined,
    dismiss: () => log.push(name),
  };
}

describe("Escape", () => {
  test("reaches only the overlay on top, then the one below", () => {
    const stack = createOverlayStack();
    const log: string[] = [];
    stack.push(overlay("settings", log));
    const closeConfirm = stack.push(overlay("confirm", log));
    const e = press("Escape");
    stack.onKeyDown(e);
    expect(log).toEqual(["confirm"]);
    expect(e.defaultPrevented).toBe(true);
    closeConfirm();
    stack.onKeyDown(press("Escape"));
    expect(log).toEqual(["confirm", "settings"]);
  });

  test("closing a lower overlay leaves the top one on top", () => {
    const stack = createOverlayStack();
    const log: string[] = [];
    const closeMenu = stack.push(overlay("menu", log, false));
    stack.push(overlay("rename", log));
    closeMenu();
    stack.onKeyDown(press("Escape"));
    expect(log).toEqual(["rename"]);
  });

  test("is left alone when a child took it, an IME has it, or nothing is open", () => {
    const stack = createOverlayStack();
    const free = press("Escape");
    stack.onKeyDown(free);
    expect(free.defaultPrevented).toBe(false);

    const log: string[] = [];
    stack.push(overlay("dialog", log));
    stack.onKeyDown(press("Escape", { defaultPrevented: true }));
    stack.onKeyDown(press("Escape", { isComposing: true }));
    stack.onKeyDown(press("Escape", { keyCode: 229 }));
    expect(log).toEqual([]);
  });

  test("held down closes one overlay, not all of them", () => {
    const stack = createOverlayStack();
    const log: string[] = [];
    stack.push(overlay("dialog", log));
    const held = press("Escape", { repeat: true });
    stack.onKeyDown(held);
    expect(log).toEqual([]);
    expect(held.defaultPrevented).toBe(true);
  });
});

describe("isSubmitKey", () => {
  const on = (tagName: string, type?: string) =>
    ({ tagName, type }) as unknown as EventTarget;

  test("Enter submits from a single-line field only", () => {
    expect(isSubmitKey(press("Enter", { target: on("INPUT", "text") }))).toBe(
      true,
    );
    expect(
      isSubmitKey(press("Enter", { target: on("INPUT", "checkbox") })),
    ).toBe(false);
    expect(isSubmitKey(press("Enter", { target: on("TEXTAREA") }))).toBe(false);
    expect(isSubmitKey(press("Enter", { target: on("BUTTON") }))).toBe(false);
  });

  test("the chord submits from anywhere, and a held key from nowhere", () => {
    const target = on("TEXTAREA");
    expect(isSubmitKey(press("Enter", { target, metaKey: true }))).toBe(true);
    expect(isSubmitKey(press("Enter", { target, ctrlKey: true }))).toBe(true);
    expect(
      isSubmitKey(press("Enter", { target, metaKey: true, repeat: true })),
    ).toBe(false);
    expect(
      isSubmitKey(
        press("Enter", { target: on("INPUT", "text"), shiftKey: true }),
      ),
    ).toBe(false);
  });
});

describe("step", () => {
  const dialog = ["close", "name", "save"];
  const menu = ["one", "two"];

  test("leaves Tab to the browser inside a region and wraps at its ends", () => {
    expect(step([dialog], "close", false)).toBe("native");
    expect(step([dialog], "save", false)).toBe("close");
    expect(step([dialog], "close", true)).toBe("save");
  });

  test("crosses from a dialog into the menu open over it and back", () => {
    expect(step([dialog, menu], "save", false)).toBe("one");
    expect(step([dialog, menu], "one", true)).toBe("save");
    expect(step([dialog, menu], "two", false)).toBe("close");
  });

  test("brings focus in from outside, and goes nowhere with nothing to focus", () => {
    expect(step([dialog], "page", false)).toBe("close");
    expect(step([dialog], null, true)).toBe("save");
    expect(step<string>([[]], null, false)).toBeUndefined();
  });
});
