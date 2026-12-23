import { describe, expect, test } from "bun:test";
import { SHORTCUT_GROUPS, formatChord, type ListedCombo } from "./shortcuts";

type IsNone<T> = [T] extends [never] ? true : false;

test("the type check takes a combo with a row in the list, and no other", () => {
  const listed: ListedCombo[] = [
    "mod+shift+o",
    "mod+alt+arrowup",
    "shift+?",
    "3",
    "[",
    "escape",
    "y",
  ];
  const refused: IsNone<Extract<"mod+j" | "mod+o" | "x", ListedCombo>> = true;
  expect(listed.length > 0 && refused).toBe(true);
});

describe("formatChord", () => {
  test("prints glyphs with no separator on macOS", () => {
    expect(formatChord(["mod", "shift", "O"], true)).toBe("⌘⇧O");
    expect(formatChord(["mod", "alt", "↑"], true)).toBe("⌘⌥↑");
  });

  test("prints words joined by + elsewhere", () => {
    expect(formatChord(["mod", "shift", "O"], false)).toBe("Ctrl+Shift+O");
    expect(formatChord(["esc"], false)).toBe("esc");
  });
});

describe("SHORTCUT_GROUPS", () => {
  test("no group lists the same chord twice", () => {
    for (const group of SHORTCUT_GROUPS) {
      const chords = group.shortcuts.map((s) => s.keys.join("+"));
      expect(new Set(chords).size, group.label).toBe(chords.length);
    }
  });
});
