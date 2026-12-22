/** Where a scroll region was left, remembered across mounts for the content renderers and
 *  capped, so it can't grow with every file ever opened. */

import { createContext, onCleanup, useContext } from "solid-js";
import { readLS, removeLS, writeLS } from "~/lib/storage";

const SCROLL_KEY = "heph.chat.viewer.scroll.v2";
const SCROLL_LRU_CAP = 200;

/** The first version stored private threads' file paths too, and its keys don't say whose. */
export const dropFirstVersion = (): void => removeLS("heph.chat.viewer.scroll");
dropFirstVersion();

type ScrollMap = Record<string, number>;

let unstored: ScrollMap = {};

/** Whether positions may be stored. Keys can hold file paths, so a thread not known to be
 *  ordinary keeps its own in memory. Outside a room nothing is private. */
export const ScrollStorageContext = createContext<() => boolean>(() => true);

function readScrollMap(): ScrollMap {
  const raw = readLS(SCROLL_KEY);
  if (!raw) return {};
  try {
    return JSON.parse(raw) as ScrollMap;
  } catch {
    return {};
  }
}

/** Drop every stored position. They can't be told apart by thread, and each is trivial. */
export const forgetStoredScroll = (): void => removeLS(SCROLL_KEY);

/** Insert or refresh `key` as the newest entry, evicting the oldest over the cap. Object
 *  keys keep insertion order, so re-adding one moves it to the end. */
function touchScrollEntry(
  map: ScrollMap,
  key: string,
  value: number,
): ScrollMap {
  const next = { ...map };
  delete next[key];
  next[key] = value;
  const keys = Object.keys(next);
  if (keys.length > SCROLL_LRU_CAP) delete next[keys[0]];
  return next;
}

export function rememberScroll(key: string, y: number, stored: boolean): void {
  if (stored)
    writeLS(
      SCROLL_KEY,
      JSON.stringify(touchScrollEntry(readScrollMap(), key, y)),
    );
  else unstored = touchScrollEntry(unstored, key, y);
}

export const recallScroll = (key: string): number | undefined =>
  unstored[key] ?? readScrollMap()[key];

/** Returns a ref that restores the element's `scrollTop` for `key()` on the next frame,
 *  then remembers it, debounced, on scroll. Call it in the component body, which owns the
 *  teardown; a ref callback may not create reactive primitives. */
export function createScrollMemory(
  key: () => string,
): (el: HTMLElement) => void {
  const mayStore = useContext(ScrollStorageContext);
  let detach: (() => void) | undefined;
  onCleanup(() => detach?.());

  return (el) => {
    detach?.();
    let saveTimer: ReturnType<typeof setTimeout> | undefined;
    const onScroll = () => {
      if (saveTimer !== undefined) clearTimeout(saveTimer);
      const k = key();
      const y = el.scrollTop;
      saveTimer = setTimeout(() => rememberScroll(k, y, mayStore()), 150);
    };
    const frame = requestAnimationFrame(() => {
      const y = recallScroll(key());
      if (typeof y === "number") el.scrollTop = y;
    });
    el.addEventListener("scroll", onScroll, { passive: true });
    detach = () => {
      cancelAnimationFrame(frame);
      if (saveTimer !== undefined) clearTimeout(saveTimer);
      el.removeEventListener("scroll", onScroll);
    };
  };
}
