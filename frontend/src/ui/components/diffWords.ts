/** Which removed line became which added one, and what changed between the two. */

/** A changed stretch of a line, as character offsets. */
export interface Range {
  from: number;
  to: number;
}

export interface LinePair {
  del: number;
  add: number;
  /** What the removed line lost. */
  lost: Range[];
  /** What the added line gained. */
  gained: Range[];
}

/** How much of two lines must be shared for one to count as an edit of the other. */
const ALIKE = 0.5;
/** Past these a comparison costs more than it says, and the lines keep their tint alone. */
const LONGEST = 500;
const MOST_PAIRS = 2500;

/** Words, runs of space, and single marks. */
const tokensOf = (line: string): string[] =>
  line.match(/[\p{L}\p{N}_]+|\s+|[^\p{L}\p{N}_\s]/gu) ?? [];

const isSpace = (token: string): boolean => token.trim() === "";

/** The share of two lines' text that is the same words, whatever their order. */
function likeness(a: string[], b: string[]): number {
  const left = new Map<string, number>();
  let total = 0;
  for (const token of a)
    if (!isSpace(token)) {
      left.set(token, (left.get(token) ?? 0) + 1);
      total += token.length;
    }
  let shared = 0;
  for (const token of b) {
    if (isSpace(token)) continue;
    total += token.length;
    const held = left.get(token) ?? 0;
    if (held > 0) {
      left.set(token, held - 1);
      shared += token.length;
    }
  }
  return total === 0 ? 0 : (2 * shared) / total;
}

/** Walks the longest common run of two lists, telling `step` what each move was. */
function align(
  rows: number,
  columns: number,
  score: (row: number, column: number) => number,
  step: (move: "both" | "row" | "column", row: number, column: number) => void,
): void {
  const best = Array.from(
    { length: rows + 1 },
    () => new Float64Array(columns + 1),
  );
  for (let i = rows - 1; i >= 0; i--)
    for (let j = columns - 1; j >= 0; j--) {
      const both = score(i, j);
      best[i][j] = Math.max(
        both > 0 ? best[i + 1][j + 1] + both : 0,
        best[i + 1][j],
        best[i][j + 1],
      );
    }
  let i = 0;
  let j = 0;
  while (i < rows && j < columns) {
    const both = score(i, j);
    if (both > 0 && best[i][j] === best[i + 1][j + 1] + both)
      step("both", i++, j++);
    else if (best[i][j] === best[i + 1][j]) step("row", i++, j);
    else step("column", i, j++);
  }
  while (i < rows) step("row", i++, j);
  while (j < columns) step("column", i, j++);
}

/** Joins stretches with only space between them, so a rewritten phrase reads as one. */
function joined(ranges: Range[], line: string): Range[] {
  const out: Range[] = [];
  for (const range of ranges) {
    const last = out.at(-1);
    if (last && isSpace(line.slice(last.to, range.from))) last.to = range.to;
    else out.push({ ...range });
  }
  return out.filter(({ from, to }) => !isSpace(line.slice(from, to)));
}

function changes(before: string, after: string): Omit<LinePair, "del" | "add"> {
  const a = tokensOf(before);
  const b = tokensOf(after);
  const lost: Range[] = [];
  const gained: Range[] = [];
  let at = 0;
  let to = 0;
  align(
    a.length,
    b.length,
    (i, j) => (a[i] === b[j] ? 1 : 0),
    (move, i, j) => {
      if (move === "both") {
        at += a[i].length;
        to += b[j].length;
      } else if (move === "row") {
        lost.push({ from: at, to: at + a[i].length });
        at += a[i].length;
      } else {
        gained.push({ from: to, to: to + b[j].length });
        to += b[j].length;
      }
    },
  );
  return { lost: joined(lost, before), gained: joined(gained, after) };
}

/** Pairs a block's removed lines with the added lines they became, in order. A line with no
 *  close match is in no pair. */
export function pairLines(removed: string[], added: string[]): LinePair[] {
  if (removed.length * added.length > MOST_PAIRS) return [];
  const words = (line: string): string[] =>
    line.length > LONGEST ? [] : tokensOf(line);
  const before = removed.map(words);
  const after = added.map(words);
  const alike = before.map((a) => after.map((b) => likeness(a, b)));
  const pairs: LinePair[] = [];
  align(
    removed.length,
    added.length,
    (i, j) => (alike[i][j] >= ALIKE ? alike[i][j] : 0),
    (move, del, add) => {
      if (move === "both")
        pairs.push({ del, add, ...changes(removed[del], added[add]) });
    },
  );
  return pairs;
}
