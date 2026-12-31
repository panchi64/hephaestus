/** Which of a running turn's work stays written in the lane, and which folds into bars. */

import type { TrailEntry } from "./blocks";
import { liveSteps, type Progress } from "./workShape";

/** How far the lane may stand past the message beside it before anything folds. */
export const OVERHANG_PX = 96;

/** What folds together: a remark and the steps it led to. */
export interface WorkUnit {
  id: string;
  entries: TrailEntry[];
  /** Something in it is going on now. */
  live: boolean;
}

export function workUnits(trail: TrailEntry[], progress: Progress): WorkUnit[] {
  const units: WorkUnit[] = [];
  for (const entry of trail) {
    const open = units.at(-1);
    const live =
      entry.kind === "steps" && liveSteps(entry.groups, progress).length > 0;
    if (entry.kind === "steps" && open?.entries.at(-1)?.kind === "note") {
      open.entries.push(entry);
      open.live ||= live;
    } else units.push({ id: entry.id, entries: [entry], live });
  }
  return units;
}

/** How many units, oldest first, are left to the bars: the fewest that bring the rest within
 *  `budget`. Units with something going on and the newest settled one are always written, and
 *  the `already` folded stay so, or rows would jump back in as an answer grows. */
export function foldedCount(
  units: WorkUnit[],
  heightOf: (id: string) => number,
  budget: number,
  already: number,
): number {
  const firstLive = units.findIndex(({ live }) => live);
  const newestSettled = units.findLastIndex(({ live }) => !live);
  const most = Math.max(
    0,
    Math.min(
      firstLive < 0 ? units.length : firstLive,
      newestSettled < 0 ? units.length : newestSettled,
    ),
  );
  let count = already;
  let written = units
    .slice(count)
    .reduce((sum, { id }) => sum + heightOf(id), 0);
  while (count < most && written > budget) {
    written -= heightOf(units[count].id);
    count += 1;
  }
  return count;
}
