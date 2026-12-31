/** The start of a diff too long to draw at once. */

import type { DiffFile, DiffHunk, DiffLine } from "./diffParse";

/** Past a few thousand lines, drawing takes seconds. */
const FIRST_LINES = 1000;

/** `hunk`'s first `room` lines. A cut inside a rewritten block keeps the start of both its
 *  sides, or it would read as lines removed and nothing added. */
function cutHunk(hunk: DiffHunk, room: number): DiffLine[] {
  const { lines } = hunk;
  if (lines.length <= room) return lines;
  const isDel = (i: number): boolean => lines[i]?.kind === "del";
  const isAdd = (i: number): boolean => lines[i]?.kind === "add";
  let from = room;
  while (isAdd(from - 1)) from--;
  while (isDel(from - 1)) from--;
  let middle = from;
  while (isDel(middle)) middle++;
  let end = middle;
  while (isAdd(end)) end++;
  if (middle === from || end === middle) return lines.slice(0, room);
  // Half the room each, and whatever a short side can't use goes to the other.
  const half = Math.floor((room - from) / 2);
  const adds = Math.min(
    end - middle,
    Math.max(half, room - from - (middle - from)),
  );
  const dels = Math.min(middle - from, room - from - adds);
  const hidden = middle - from - dels;
  return [
    ...lines.slice(0, from + dels),
    ...(hidden > 0
      ? [{ kind: "note" as const, text: `${hidden} more removed below` }]
      : []),
    ...lines.slice(middle, middle + adds),
  ];
}

const counted = (lines: DiffLine[]): number =>
  lines.filter(({ kind }) => kind !== "note").length;

/** The first lines of a patch, and how many are left out. */
export function firstLines(
  files: DiffFile[],
  most = FIRST_LINES,
): { files: DiffFile[]; left: number } {
  let room = most;
  let left = 0;
  const cut = files.map((file) => ({
    ...file,
    hunks: file.hunks.flatMap((hunk) => {
      const lines = room > 0 ? cutHunk(hunk, room) : [];
      const missing = counted(hunk.lines) - counted(lines);
      left += missing;
      // Nothing is drawn after a gap, or the lines in it would go unnoticed.
      room = missing > 0 ? 0 : room - lines.length;
      return lines.length > 0 ? [{ ...hunk, lines }] : [];
    }),
  }));
  if (left === 0) return { files, left };
  const begun = cut.filter(
    ({ hunks }, i) => hunks.length > 0 || files[i].hunks.length === 0,
  );
  return { files: begun, left };
}
