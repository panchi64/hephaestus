/** Which rows and headings of the thread list are arriving, and which are only there. */

import { createArrivalTracker } from "./arrivals";
import type { ChatSummary } from "./model";

/** The Private section, whose heading stays while its threads come and go. */
export const PRIVATE_SECTION = "private";

/** A section as it is drawn: its key and its rows' thread ids, top to bottom. */
export interface DrawnSection {
  key: string;
  rows: readonly string[];
}

export interface RailArrival {
  /** `new` draws the whole heading; `relit` only its rule, under a heading that stayed. */
  heading(key: string): "new" | "relit" | undefined;
  row(id: string): boolean;
}

export interface RailArrivals {
  /** Everything not listed before. Call it only with a list that is on screen: what is in
   *  it is known from then on, drawn or not. `open` says the list was read with the Private
   *  area open. */
  read(
    list: readonly ChatSummary[],
    drawn: readonly DrawnSection[],
    open: boolean,
  ): RailArrival;
  /** The Private area shut, so opening it brings its threads back as arrivals. */
  lock(): void;
}

/** Follows the list for as long as the rail is mounted. A row that moved, left with a
 *  project or a search and came back, or was read again is known, and arrives once. */
export function createRailArrivals(): RailArrivals {
  const known = new Set<string>();
  const headings = new Set<string>();
  // Kept past the read that drops them: the lock can reach the list before `lock()`.
  const privateIds = new Set<string>();
  let arrivals = createArrivalTracker([]);
  let first = true;
  let shut = true;

  return {
    read(list, drawn, open) {
      const fresh = arrivals(list.map((s) => s.id));
      for (const s of list) {
        known.add(s.id);
        if (s.private) privateIds.add(s.id);
        else privateIds.delete(s.id);
      }
      const arriving = new Map<string, "new" | "relit">();
      for (const { key, rows } of drawn) {
        const brings = rows.some((id) => fresh.has(id));
        if (!headings.has(key) && (first || brings)) arriving.set(key, "new");
        else if (key === PRIVATE_SECTION && shut && brings)
          arriving.set(key, "relit");
        headings.add(key);
      }
      first = false;
      if (open) shut = false;
      return {
        heading: (key) => arriving.get(key),
        row: (id) => fresh.has(id),
      };
    },
    lock() {
      for (const id of privateIds) known.delete(id);
      privateIds.clear();
      arrivals = createArrivalTracker([...known]);
      shut = true;
    },
  };
}
