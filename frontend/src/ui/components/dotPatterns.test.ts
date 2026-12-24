import { describe, expect, test } from "bun:test";
import { PATTERN_COLS, PATTERN_PATHS, PATTERNS } from "./dotPatterns";

const cols = Array.from({ length: PATTERN_COLS }, (_, col) => col);

describe("the work patterns", () => {
  test("no step is blank, so work never looks as if it stopped", () => {
    for (const paths of Object.values(PATTERN_PATHS))
      for (const path of paths) expect(path).not.toBe("");
  });

  test("the step held under reduced motion exists", () => {
    for (const { still, steps } of Object.values(PATTERNS))
      expect(steps[still]).toBeDefined();
  });

  test("one bit flips a step, never beside the last, so the bits don't seem to slide", () => {
    const { steps } = PATTERNS.run;
    const flipped = steps.map((lit, i) => {
      const next = steps[(i + 1) % steps.length];
      return cols.filter((col) => lit(col, 0) !== next(col, 0));
    });
    for (const [i, change] of flipped.entries()) {
      expect(change).toHaveLength(1);
      const [after] = flipped[(i + 1) % flipped.length];
      expect(Math.abs(change[0] - after)).toBeGreaterThan(1);
    }
  });

  test("compacting packs the same dots closer", () => {
    const count = (path: string) => path.split("M").length;
    const sizes = new Set(PATTERN_PATHS.compact.map(count));
    expect(sizes.size).toBe(1);
  });
});
