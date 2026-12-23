/** The dots of a braille progress bar. */

import { dotsPath } from "./dotPath";

const GLYPHS = 40;
const GLYPH_COLS = 2;
export const PROGRESS_COLS = GLYPHS * GLYPH_COLS;
export const PROGRESS_ROWS = 4;
const GLYPH_DOTS = GLYPH_COLS * PROGRESS_ROWS;

/** The track: the bottom row, which the fill covers as it comes. */
export const PROGRESS_TRACK = dotsPath(
  PROGRESS_COLS,
  PROGRESS_ROWS,
  (_col, row) => row === PROGRESS_ROWS - 1,
);

/** How many dots a percentage lights. Rounded down, so the bar is full only at the end. */
export const progressDots = (percent: number): number =>
  Math.floor((percent / 100) * GLYPHS * GLYPH_DOTS);

/** The order dots light in: glyph by glyph, each from its bottom row up, left then right. */
export function progressOrder(col: number, row: number): number {
  const glyph = Math.floor(col / GLYPH_COLS);
  const fromBottom = PROGRESS_ROWS - 1 - row;
  return glyph * GLYPH_DOTS + fromBottom * GLYPH_COLS + (col % GLYPH_COLS);
}

export const progressPath = (percent: number): string => {
  const lit = progressDots(percent);
  return dotsPath(
    PROGRESS_COLS,
    PROGRESS_ROWS,
    (col, row) => progressOrder(col, row) < lit,
  );
};
