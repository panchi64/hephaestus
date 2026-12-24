import { describe, expect, test } from "bun:test";
import {
  PROGRESS_COLS,
  PROGRESS_ROWS,
  progressDots,
  progressOrder,
  progressPath,
} from "./progressDots";

describe("the braille progress bar", () => {
  test("a glyph fills from its bottom row up, left dot then right, before the next", () => {
    const order: string[] = [];
    for (let col = 0; col < 4; col++)
      for (let row = 0; row < PROGRESS_ROWS; row++)
        order[progressOrder(col, row)] = `${col},${row}`;
    expect(order).toEqual([
      ...["0,3", "1,3", "0,2", "1,2", "0,1", "1,1", "0,0", "1,0"],
      ...["2,3", "3,3", "2,2", "3,2", "2,1", "3,1", "2,0", "3,0"],
    ]);
  });

  test("it holds 320 steps, and is full only at the end", () => {
    expect(PROGRESS_COLS * PROGRESS_ROWS).toBe(320);
    expect([0, 0.32, 2.5, 50, 99.99, 100].map(progressDots)).toEqual([
      0, 1, 8, 160, 319, 320,
    ]);
    const drawn = (percent: number) => progressPath(percent).split("M").length;
    expect(drawn(50) - 1).toBe(160);
  });
});
