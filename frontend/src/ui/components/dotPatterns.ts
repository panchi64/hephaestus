/** The moving picture for each kind of work (design §8). */

import { dotsPath } from "./dotPath";

export type WorkKind =
  "think" | "read" | "search" | "run" | "send" | "write" | "compact";

/** Three braille characters. */
export const PATTERN_COLS = 6;
export const PATTERN_ROWS = 4;

type Lit = (col: number, row: number) => boolean;

interface Pattern {
  stepMs: number;
  /** Which dots are lit at each step, in order. */
  steps: Lit[];
  /** The step held under reduced motion. */
  still: number;
}

/** Steps drawn by hand: rows top to bottom, split by `/`. */
const drawn = (...frames: string[]): Lit[] =>
  frames.map((frame) => {
    const rows = frame.split("/");
    return (col, row) => rows[row][col] === "#";
  });

const each = (
  count: number,
  lit: (step: number, ...at: Parameters<Lit>) => boolean,
): Lit[] =>
  Array.from(
    { length: count },
    (_, step): Lit =>
      (col, row) =>
        lit(step, col, row),
  );

/** One bit a column, and the column that flips at each step. Every column flips twice, so
 *  the sequence closes; neighbours never flip in a row, or the bits would seem to slide. */
const BITS = [0, 1, 0, 0, 1, 1];
const FLIPS = [0, 3, 5, 2, 4, 1, 3, 0, 4, 1, 5, 2];
const bitUp = (step: number, col: number): boolean =>
  (BITS[col] + FLIPS.slice(0, step).filter((flip) => flip === col).length) %
    2 ===
  1;

export const PATTERNS: Record<WorkKind, Pattern> = {
  // Three beats taking turns, then a rest.
  think: {
    stepMs: 220,
    steps: each(
      4,
      (step, col, row) => row === 2 || (row === 1 && col >> 1 === step),
    ),
    still: 1,
  },
  // One line passing over the page.
  read: {
    stepMs: 150,
    steps: each(6, (step, col) => col === 5 - step),
    still: 2,
  },
  // A full field thinned to one find.
  search: {
    stepMs: 190,
    steps: drawn(
      "######/######/######/######",
      "##.###/######/#.####/###.##",
      "#.#.##/.####./#.##.#/.##.#.",
      "#....#/..##../#.##../....#.",
      "....#./..##../..##../#.....",
      "....../..##../..##../......",
      "....../..##../..##../......",
      "....../..##../..##../......",
      "....../..##../..##../......",
    ),
    still: 3,
  },
  // Bits flipping in a register.
  run: {
    stepMs: 140,
    steps: each(FLIPS.length, (step, col, row) => bitUp(step, col) === row < 2),
    still: 0,
  },
  // A note passed across, and the other side wakes up.
  send: {
    stepMs: 150,
    steps: drawn(
      "....../##...#/##...#/......",
      "....../###..#/###..#/......",
      "....../##.#.#/##.#.#/......",
      "....../##..##/##..##/......",
      "....##/##..##/##..##/....##",
      "....##/##..##/##..##/....##",
      "....##/##..##/##..##/....##",
    ),
    still: 2,
  },
  // Lines filling in, held full for a moment.
  write: {
    stepMs: 60,
    steps: each(30, (step, col, row) => row * PATTERN_COLS + col <= step),
    still: 14,
  },
  // Loose dots pressed into a block: the same twelve, closer together.
  compact: {
    stepMs: 260,
    steps: drawn(
      "#.#.#./.#.#.#/#.#.#./.#.#.#",
      "#.#.#./.#.#.#/#.#.#./.#.#.#",
      "....../#.#.#./.#.###/####.#",
      "....../....../######/######",
      "....../....../######/######",
      "....../....../######/######",
    ),
    still: 2,
  },
};

/** Each pattern's steps as SVG paths. */
export const PATTERN_PATHS: Record<WorkKind, string[]> = (() => {
  const paths = (kind: WorkKind) =>
    PATTERNS[kind].steps.map((lit) =>
      dotsPath(PATTERN_COLS, PATTERN_ROWS, lit),
    );
  return {
    think: paths("think"),
    read: paths("read"),
    search: paths("search"),
    run: paths("run"),
    send: paths("send"),
    write: paths("write"),
    compact: paths("compact"),
  };
})();
