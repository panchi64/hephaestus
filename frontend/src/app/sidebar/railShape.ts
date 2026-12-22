import { createSignal, type Accessor } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";

const WIDTH_KEY = "heph.sidebar.width";
const COLLAPSED_KEY = "heph.sidebar.collapsed";
const DEFAULT_WIDTH = 248;
const MIN_WIDTH = 208;
const MAX_WIDTH = 420;
/** The collapsed rail: one 32px button and 8px of padding either side. */
export const COLLAPSED_WIDTH = 48;
/** Below this the open rail would leave the page too little room to stand beside it. */
export const NARROW_WINDOW = "(width < 768px)";

export function clampWidth(w: number): number {
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(w)));
}

function loadWidth(): number {
  const raw = readLS(WIDTH_KEY);
  const n = raw ? Number(raw) : NaN;
  return Number.isFinite(n) ? clampWidth(n) : DEFAULT_WIDTH;
}

// Module scope: the shell sizes the rail, the rail draws its own toggle, and a key
// binding flips it, all against the same state.
const [width, setWidth] = createSignal(loadWidth());
/** The operator's choice for a wide window. A narrow one neither reads nor writes it. */
const [chosen, setChosen] = createSignal(readLS(COLLAPSED_KEY) === "1");
const [narrow, setNarrow] = createSignal(
  typeof matchMedia !== "undefined" && matchMedia(NARROW_WINDOW).matches,
);
const [over, setOver] = createSignal(false);

/** Whether the rail is drawn as its strip of icons. */
export const railCollapsed: Accessor<boolean> = () =>
  narrow() ? !over() : chosen();

/** Whether the window is too narrow for the open rail to stand beside the page. */
export const railNarrow: Accessor<boolean> = narrow;

/** Whether the rail is open on a narrow window, where it lies over the page. */
export const railOverPage: Accessor<boolean> = () => narrow() && over();

export function setRailNarrow(next: boolean): void {
  setNarrow(next);
  setOver(false);
}

export function setRailCollapsed(next: boolean): void {
  if (narrow()) {
    setOver(!next);
    return;
  }
  setChosen(next);
  writeLS(COLLAPSED_KEY, next ? "1" : "0");
}

export function toggleRailCollapsed(): void {
  setRailCollapsed(!railCollapsed());
}

/** Puts an open rail away on a narrow window; on a wide one it does nothing. */
export function closeRailOverPage(): void {
  setOver(false);
}

/** The rail's dragged width. The live signal tracks the drag; only the settled
 *  value is written. */
export const railWidth: Accessor<number> = () =>
  railCollapsed() ? COLLAPSED_WIDTH : width();

export function resizeRail(deltaX: number): void {
  setWidth((w) => clampWidth(w + deltaX));
}

export function persistRailWidth(): void {
  writeLS(WIDTH_KEY, String(width()));
}
