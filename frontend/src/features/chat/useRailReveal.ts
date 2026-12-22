/** Plays the thread list in, top to bottom, where `railArrivals.ts` says it arrives. */

import { createEffect } from "solid-js";
import { playSequence, type SequenceItem } from "~/ui";
import type { ChatSummary } from "./model";
import { createRailArrivals } from "./railArrivals";

export interface RailRevealOptions {
  /** The list as drawn, or undefined until it is on screen. */
  shown: () => readonly ChatSummary[] | undefined;
  unlocked: () => boolean;
  /** Whether the list has been read since the Private area opened. */
  privateRead: () => boolean;
  /** The list, whose sections carry `data-section` and rows `data-row-id`. */
  list: () => HTMLElement | undefined;
  /** The strip of rows that stands in for the list while the rail is `collapsed`. */
  strip: () => HTMLElement | undefined;
  collapsed: () => boolean;
}

const rowsIn = (el: HTMLElement): HTMLElement[] => [
  ...el.querySelectorAll<HTMLElement>("[data-row-id]"),
];

/** A row, and the agent threads hung under it, which follow it as one piece. */
function rowAndLog(row: HTMLElement): SequenceItem[] {
  const log = row.nextElementSibling;
  return log instanceof HTMLElement && "threadLog" in log.dataset
    ? [
        { el: row, as: "row" },
        { el: log, as: "log", slots: 0 },
      ]
    : [{ el: row, as: "row" }];
}

export function useRailReveal(options: RailRevealOptions): void {
  const arrivals = createRailArrivals();

  // Ahead of the read below, so an unlock in the same flush finds them forgotten.
  createEffect(
    () => options.unlocked(),
    (open, before) => {
      if (before && !open) arrivals.lock();
    },
  );

  createEffect(
    () => ({
      shown: options.shown(),
      privateRead: options.privateRead(),
      collapsed: options.collapsed(),
    }),
    ({ shown, privateRead, collapsed }) => {
      const list = options.list();
      if (!shown || !list) return;
      const sections = [
        ...list.querySelectorAll<HTMLElement>("[data-section]"),
      ].map((el) => ({ el, key: el.dataset.section!, rows: rowsIn(el) }));
      const arrival = arrivals.read(
        shown,
        sections.map(({ key, rows }) => ({
          key,
          rows: rows.map((row) => row.dataset.rowId!),
        })),
        privateRead,
      );
      const arriving = (rows: HTMLElement[]) =>
        rows.filter((row) => arrival.row(row.dataset.rowId!));

      const strip = options.strip();
      if (collapsed && strip) {
        playSequence(
          arriving(rowsIn(strip)).map((el) => ({ el, as: "row" })),
          strip,
        );
        return;
      }
      playSequence(
        sections.flatMap(({ el, key, rows }): SequenceItem[] => {
          const heading = arrival.heading(key);
          return [
            ...(heading ? [{ el, as: heading, slots: 2 }] : []),
            ...arriving(rows).flatMap(rowAndLog),
          ];
        }),
        list,
      );
    },
  );
}
