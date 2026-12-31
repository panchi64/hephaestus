/** Where a transcript draws the work of its turns, by the room there is beside the text. */

import {
  createContext,
  createSignal,
  onCleanup,
  useContext,
  type Accessor,
} from "solid-js";

/** `lane` writes it out in the margin, `ribbon` marks it there, and `strip` marks it above the
 *  answer. */
export type WorkPlacement = "lane" | "ribbon" | "strip";

/** The lane's width, what of it is kept for the stack of bars, and the space between the
 *  margin's rule and the text. */
export const LANE_PX = 236;
export const STACK_PX = 36;
export const MARGIN_GAP_PX = 22;

/** Room for the lane, or for the ribbon and its rule, clear of the pane's edge. */
const LANE_ROOM = LANE_PX + MARGIN_GAP_PX + 12;
const RIBBON_ROOM = 64;

export function placementFor(room: number): WorkPlacement {
  if (room >= LANE_ROOM) return "lane";
  return room >= RIBBON_ROOM ? "ribbon" : "strip";
}

export const WorkPlacementContext = createContext<Accessor<WorkPlacement>>(
  () => "strip",
);

export const useWorkPlacement = (): Accessor<WorkPlacement> =>
  useContext(WorkPlacementContext);

/** A turn's side padding (`MessageItem`), which the margin runs over. */
const TURN_INSET = 16;

export interface WorkPlacementApi {
  placement: Accessor<WorkPlacement>;
  /** `ref` for the scrolling pane. */
  paneRef: (el: HTMLElement) => void;
  /** `ref` for the column the turns are set in. */
  columnRef: (el: HTMLElement) => void;
}

export function createWorkPlacement(): WorkPlacementApi {
  const [placement, setPlacement] = createSignal<WorkPlacement>("strip");
  let pane: HTMLElement | undefined;
  let column: HTMLElement | undefined;
  const measure = (): void => {
    if (!pane || !column) return;
    const from = pane.getBoundingClientRect().left;
    const to = column.getBoundingClientRect().left + TURN_INSET;
    setPlacement(placementFor(to - from));
  };
  const observer = new ResizeObserver(measure);
  onCleanup(() => observer.disconnect());
  return {
    placement,
    paneRef: (el) => {
      pane = el;
      observer.observe(el);
    },
    columnRef: (el) => {
      column = el;
    },
  };
}
