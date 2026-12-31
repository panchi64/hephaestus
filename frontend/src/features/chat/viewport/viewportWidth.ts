/**
 * The side panel's width: one number for every thread and every view, moved only by the
 * operator's drag. The stored preference is clamped when read, never when the row
 * shrinks, so one narrow session doesn't trim a width set on a wide display.
 */

import { createSignal } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";

const WIDTH_KEY = "heph.chat.viewport.w";

const WIDTH_DEFAULT = 480;
/** The narrowest a tab strip and any view under it stay usable at. */
const WIDTH_MIN = 420;
const WIDTH_MAX = 1200;
/** What the panel is given even where the transcript has to go under its own minimum. */
const WIDTH_FLOOR = 320;
/** What the conversation keeps however wide the panel is dragged. */
const TRANSCRIPT_MIN = 480;

/** The width the conversation and the panel share. Measured off their row, since the nav
 *  rail and the shell's padding are already spent by then; `Infinity` until measured. */
const [availableWidth, setAvailableWidth] = createSignal(Infinity);

export { setAvailableWidth };

/** How far the panel can be dragged now. On a row too narrow for the minimum, the ceiling
 *  wins and the panel takes what there is rather than pushing the transcript off the edge. */
export function widthLimits(): { min: number; max: number } {
  const max = Math.max(
    WIDTH_FLOOR,
    Math.min(WIDTH_MAX, availableWidth() - TRANSCRIPT_MIN),
  );
  return { min: Math.min(WIDTH_MIN, max), max };
}

export function clampWidth(width: number): number {
  const { min, max } = widthLimits();
  return Math.min(max, Math.max(min, width));
}

let storedWidth = Number(readLS(WIDTH_KEY)) || WIDTH_DEFAULT;
const [revision, setRevision] = createSignal(0);

export function panelWidth(): number {
  revision();
  return clampWidth(storedWidth);
}

export function setPanelWidth(width: number): void {
  storedWidth = clampWidth(width);
  setRevision((n) => n + 1);
  writeLS(WIDTH_KEY, String(storedWidth));
}

export const resetPanelWidth = (): void => setPanelWidth(WIDTH_DEFAULT);

/** Keep the shared width current for `row`. The first read is synchronous, or the panel
 *  would paint one frame at a width the row can't hold. Returns the disconnect. */
export function observeAvailableWidth(row: HTMLElement): () => void {
  setAvailableWidth(row.clientWidth);
  const observer = new ResizeObserver(([entry]) => {
    setAvailableWidth(entry.contentRect.width);
  });
  observer.observe(row);
  return () => observer.disconnect();
}

export interface PanelResize {
  /** The drag in flight, else the stored preference. */
  liveWidth: () => number;
  /** `dx` is the pointer's delta; the panel is on the right, so rightward narrows it. */
  onResize: (dx: number) => void;
  onResizeEnd: () => void;
}

/** The panel's drag. The live width is an override held in memory, so a move writes no
 *  storage and a bare click on the handle persists nothing. */
export function createPanelResize(): PanelResize {
  const [drag, setDrag] = createSignal<number | null>(null);
  // Several moves can land before a flush, so each starts from the last one's result.
  let live: number | null = null;
  return {
    liveWidth: () => drag() ?? panelWidth(),
    onResize: (dx) => {
      live = clampWidth((live ?? panelWidth()) - dx);
      setDrag(live);
    },
    onResizeEnd: () => {
      if (live !== null) setPanelWidth(live);
      live = null;
      setDrag(null);
    },
  };
}
