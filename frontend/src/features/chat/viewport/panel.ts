/**
 * What the side panel shows, as a value: one selected tab, and optionally a second view
 * pinned below it. Pure, so the rules are testable without a DOM.
 *
 * Only the operator adds the second view, and opening a view never rearranges or resizes
 * what is already on screen.
 */

import type { SurfaceId } from "./surfaces";

export interface PanelState {
  open: boolean;
  /** Kept while the panel is shut, so it reopens where it was. */
  tab: SurfaceId | null;
  below: PinnedView | null;
}

export interface PinnedView {
  surface: SurfaceId;
  /** Its share of the panel's height, 0..1. */
  ratio: number;
}

/** What is on screen: the stored state with every view that has nothing to show left out. */
export interface VisiblePanel {
  tab: SurfaceId;
  below: PinnedView | null;
}

export const CLOSED_PANEL: PanelState = { open: false, tab: null, below: null };

const DEFAULT_RATIO = 0.4;

/** The shortest panel body worth sharing between two views, in px. */
export const ROOM_FOR_TWO = 440;

export const clampRatio = (ratio: number): number =>
  Math.min(0.8, Math.max(0.2, ratio));

/**
 * What an open panel draws, given the views that have something to show in tab order, or
 * null when it is shut or none has. A stored view that is empty right now is skipped
 * rather than forgotten, so it comes back when it has something again.
 *
 * Without room for two (`alone`), the one last worked in is drawn alone and the pin is kept.
 */
export function visiblePanel(
  panel: PanelState,
  available: readonly SurfaceId[],
  alone?: { focused: SurfaceId | null },
): VisiblePanel | null {
  if (!panel.open) return null;
  const below =
    panel.below && available.includes(panel.below.surface) ? panel.below : null;
  const stored = panel.tab !== null && available.includes(panel.tab);
  const tab = stored
    ? panel.tab
    : available.find((id) => id !== below?.surface);
  if (alone && tab && below)
    return {
      tab: alone.focused === below.surface ? below.surface : tab,
      below: null,
    };
  if (tab) return { tab, below: below?.surface === tab ? null : below };
  return below ? { tab: below.surface, below: null } : null;
}

/** Open the panel on `id`. A view already pinned below stays there. */
export const selectTab = (panel: PanelState, id: SurfaceId): PanelState =>
  panel.below?.surface === id
    ? { ...panel, open: true }
    : { ...panel, open: true, tab: id };

/** Pin `id` below. When it was the selected tab, `next` takes its place above. */
export function pinBelow(
  panel: PanelState,
  id: SurfaceId,
  next: SurfaceId | undefined,
): PanelState {
  const tab = panel.tab === id ? next : panel.tab;
  if (!tab || tab === id) return panel;
  return {
    open: true,
    tab,
    below: { surface: id, ratio: panel.below?.ratio ?? DEFAULT_RATIO },
  };
}

export const unpin = (panel: PanelState): PanelState => ({
  ...panel,
  below: null,
});

export const resizeBelow = (panel: PanelState, ratio: number): PanelState =>
  panel.below
    ? { ...panel, below: { ...panel.below, ratio: clampRatio(ratio) } }
    : panel;
