/** A hunk's lines ready to draw: highlighted, their changed words marked, and set side by
 *  side where there is room. */

import {
  highlightCode,
  markRanges,
  plainCode,
  splitHighlightedLines,
} from "./codeHighlight";
import type { DiffHunk, DiffLine } from "./diffParse";
import { pairLines, type Range } from "./diffWords";

export interface DiffRow {
  line: DiffLine;
  /** The line's code: escaped source in highlighting spans. */
  html: string;
}

/** Either one row across both sides (a note), or the two sides of one line. */
export interface SplitRow {
  note?: DiffRow;
  left?: DiffRow;
  right?: DiffRow;
}

/** Whether some unchanged line of the file has another number now, so that its old numbers
 *  need a column of their own. */
export const isRenumbered = (hunks: readonly DiffHunk[]): boolean =>
  hunks.some(({ lines }) =>
    lines.some(
      ({ kind, oldNo, newNo }) => kind === "context" && oldNo !== newNo,
    ),
  );

/** A line's numbers in one column of code. The old one is given only where it says
 *  something the new one doesn't; `main` stands alone where there is no room for both. */
export function lineNumbers(
  { oldNo, newNo }: DiffLine,
  renumbered: boolean,
): { old?: number; main?: number } {
  if (!renumbered) return { main: newNo ?? oldNo };
  return { old: oldNo === newNo ? undefined : oldNo, main: newNo };
}

/** What highlight.js may know the file's language as: its extension, else its whole name. */
export const langOf = (path: string): string =>
  path.slice(path.lastIndexOf("/") + 1).replace(/^.+\./, "");

/** One side of the hunk highlighted as a whole, so a comment or string over several lines
 *  keeps its colour. */
function highlighted(
  lines: DiffLine[],
  kinds: DiffLine["kind"][],
  lang: string,
): Map<DiffLine, string> {
  const side = lines.filter(({ kind }) => kinds.includes(kind));
  const html = highlightCode(side.map(({ text }) => text).join("\n"), lang);
  const split = html === null ? null : splitHighlightedLines(html);
  return new Map(
    side.map((line, i) => [line, split?.[i] ?? plainCode(line.text)]),
  );
}

interface Block {
  dels: DiffLine[];
  adds: DiffLine[];
}

/** Runs of removed lines with the added lines that replace them, and what lies between. */
function blocksOf(lines: DiffLine[]): (Block | DiffLine)[] {
  const out: (Block | DiffLine)[] = [];
  let block: Block | undefined;
  for (const line of lines) {
    if (line.kind === "context") {
      block = undefined;
      out.push(line);
    } else if (line.kind === "note") out.push(line);
    else {
      if (!block || (line.kind === "del" && block.adds.length > 0)) {
        block = { dels: [], adds: [] };
        out.push(block);
      }
      (line.kind === "del" ? block.dels : block.adds).push(line);
    }
  }
  return out;
}

export interface HunkRows {
  rows: DiffRow[];
  /** Built only when asked for: a narrow view never needs it. */
  split: () => SplitRow[];
}

export function hunkRows(hunk: DiffHunk, lang: string): HunkRows {
  const before = highlighted(hunk.lines, ["context", "del"], lang);
  const after = highlighted(hunk.lines, ["context", "add"], lang);
  const blocks = blocksOf(hunk.lines);
  const marks = new Map<DiffLine, Range[]>();
  const partner = new Map<DiffLine, DiffLine>();
  for (const block of blocks) {
    if (!("dels" in block)) continue;
    const texts = (side: DiffLine[]) => side.map(({ text }) => text);
    for (const { del, add, lost, gained } of pairLines(
      texts(block.dels),
      texts(block.adds),
    )) {
      marks.set(block.dels[del], lost);
      marks.set(block.adds[add], gained);
      partner.set(block.dels[del], block.adds[add]);
    }
  }
  const rowOf = (line: DiffLine, side = after): DiffRow => ({
    line,
    html: markRanges(
      side.get(line) ?? before.get(line) ?? plainCode(line.text),
      marks.get(line) ?? [],
    ),
  });

  const split = (): SplitRow[] =>
    blocks.flatMap((block): SplitRow[] => {
      if (!("dels" in block))
        return block.kind === "note"
          ? [{ note: rowOf(block) }]
          : [{ left: rowOf(block, before), right: rowOf(block) }];
      const out: SplitRow[] = [];
      let added = 0;
      let waiting: DiffLine[] = [];
      /** Sets lines with no partner beside each other, up to the next pair. */
      const settle = (upTo: number): void => {
        const fresh = block.adds.slice(added, upTo);
        for (let i = 0; i < Math.max(waiting.length, fresh.length); i++)
          out.push({
            left: waiting[i] && rowOf(waiting[i]),
            right: fresh[i] && rowOf(fresh[i]),
          });
        added = upTo;
        waiting = [];
      };
      for (const del of block.dels) {
        const add = partner.get(del);
        if (!add) {
          waiting.push(del);
          continue;
        }
        settle(block.adds.indexOf(add));
        out.push({ left: rowOf(del), right: rowOf(add) });
        added++;
      }
      settle(block.adds.length);
      return out;
    });

  return { rows: hunk.lines.map((line) => rowOf(line)), split };
}
