import { describe, expect, test } from "bun:test";
import { SURFACES } from "./surfaces";
import { figuresShown, tabDetail, tabWidth, type TabFace } from "./tabLayout";

const FIGURES: Record<string, string> = {
  tasks: "12/16",
  agents: "3",
  commands: "2 failed",
  diff: "11",
  view: "4 new",
  sources: "9",
};

const faces = (count: number, selected: number): TabFace[] =>
  SURFACES.slice(0, count).map(({ id, label }, i) => ({
    label,
    figure: FIGURES[id],
    marked: id === "plan" || id === "agents",
    selected: i === selected,
  }));

/** The strip's own padding and its two buttons. */
const CONTROLS = 80;

describe("what the tabs say", () => {
  test("every tab fits at every panel width, whichever is selected", () => {
    for (const panel of [320, 420, 480, 720, 1100])
      for (let count = 1; count <= SURFACES.length; count++)
        for (let selected = 0; selected < count; selected++) {
          const row = faces(count, selected);
          const detail = tabDetail(row, panel - CONTROLS);
          const total = row.reduce((sum, f) => sum + tabWidth(f, detail), 0);
          expect(total).toBeLessThanOrEqual(panel - CONTROLS);
        }
  });

  test("nine tabs say less as the panel narrows", () => {
    const at = (panel: number) => tabDetail(faces(9, 2), panel - CONTROLS);
    expect(at(1200)).toBe("ticks");
    expect(at(720)).toBe("figures");
    expect(at(480)).toBe("marks");
    expect(at(320)).toBe("glyphs");
  });

  test("a few tabs keep their names in a narrow panel", () => {
    expect(tabDetail(faces(2, 0), 320 - CONTROLS)).toBe("ticks");
  });

  test("marks for a list give way to its figure before any name goes", () => {
    const row = faces(9, 0).map((face, i) =>
      i === 0 ? { ...face, ticks: 8 } : face,
    );
    const named = row.reduce((sum, f) => sum + tabWidth(f, "names"), 0);
    expect(tabDetail(row, named)).toBe("names");
    expect(tabDetail(row, named + 100)).toBe("ticks");
  });

  test("room left without the names goes to the figures, failures first", () => {
    const row = faces(9, 1).map((face) => ({
      ...face,
      failed: face.label === "Commands",
    }));
    const shown = (width: number): string[] =>
      figuresShown(row, "marks", width).flatMap((on, i) =>
        on ? [row[i].label] : [],
      );
    const bare = row.reduce((sum, f) => sum + tabWidth(f, "marks"), 0);
    expect(shown(bare)).toEqual([]);
    expect(shown(bare + 65)).toEqual(["Commands"]);
    expect(shown(bare + 110)).toEqual(["Tasks", "Commands"]);
  });

  test("every tab keeps a target of at least 24px", () => {
    for (const face of faces(9, 0))
      expect(tabWidth(face, "glyphs")).toBeGreaterThanOrEqual(24);
  });
});
