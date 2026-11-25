import { describe, expect, test } from "bun:test";
import { SHORTCUT_GROUPS, formatChord } from "./shortcuts";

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
