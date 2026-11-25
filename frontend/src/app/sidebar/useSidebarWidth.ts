import { createSignal, type Accessor } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";

const WIDTH_KEY = "heph.sidebar.width";
const COLLAPSED_KEY = "heph.sidebar.collapsed";
const DEFAULT_WIDTH = 248;
const MIN_WIDTH = 208;
const MAX_WIDTH = 420;
/** The collapsed rail: one 32px button and 8px of padding either side. */
export const COLLAPSED_WIDTH = 48;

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
const [collapsed, setCollapsed] = createSignal(readLS(COLLAPSED_KEY) === "1");

export const railCollapsed: Accessor<boolean> = collapsed;

export function setRailCollapsed(next: boolean): void {
  setCollapsed(next);
  writeLS(COLLAPSED_KEY, next ? "1" : "0");
}

export function toggleRailCollapsed(): void {
  setRailCollapsed(!collapsed());
}

/** The rail's dragged width. The live signal tracks the drag; only the settled
 *  value is written. */
export function useSidebarWidth(): {
  width: Accessor<number>;
  resize: (deltaX: number) => void;
  persist: () => void;
} {
  return {
    width: () => (collapsed() ? COLLAPSED_WIDTH : width()),
    resize: (deltaX) => setWidth((w) => clampWidth(w + deltaX)),
    persist: () => writeLS(WIDTH_KEY, String(width())),
  };
}
