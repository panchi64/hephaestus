/** Where a scroll region was left, remembered across mounts.
 *
 *  Five content renderers want this and none of them is the viewport — it followed the
 *  panel's state around only because that is where it was first needed. It is a generic
 *  bit of UI memory over `~/lib/storage`, capped so a long-lived install cannot grow an
 *  unbounded map of every file ever opened. */

import { onCleanup } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";

const SCROLL_KEY = "heph.chat.viewer.scroll";
const SCROLL_LRU_CAP = 200;

function readScrollMap(): Record<string, number> {
  const raw = readLS(SCROLL_KEY);
  if (!raw) return {};
  try {
    return JSON.parse(raw) as Record<string, number>;
  } catch {
    return {};
  }
}

/** Insert/refresh `key` as the most-recently-used entry, evicting the oldest when
 *  over the cap. Plain-object key order is insertion order, so a delete+re-add
 *  moves `key` to the end and the first remaining key is genuinely the oldest. */
function touchScrollEntry(
  map: Record<string, number>,
  key: string,
  value: number,
): Record<string, number> {
  const next = { ...map };
  delete next[key];
  next[key] = value;
  const keys = Object.keys(next);
  if (keys.length > SCROLL_LRU_CAP) delete next[keys[0]];
  return next;
}

/** Returns a ref that restores the element's `scrollTop` for `key()` on the next frame,
 *  then persists it debounced ~150ms on scroll, LRU-capped at 200 entries. Call it in
 *  the component body, which owns the teardown; the ref only touches the DOM, since a
 *  ref callback may not create reactive primitives. */
export function createScrollMemory(
  key: () => string,
): (el: HTMLElement) => void {
  let detach: (() => void) | undefined;
  onCleanup(() => detach?.());

  return (el) => {
    detach?.();
    let saveTimer: ReturnType<typeof setTimeout> | undefined;
    const onScroll = () => {
      if (saveTimer !== undefined) clearTimeout(saveTimer);
      const k = key();
      const y = el.scrollTop;
      saveTimer = setTimeout(() => {
        writeLS(
          SCROLL_KEY,
          JSON.stringify(touchScrollEntry(readScrollMap(), k, y)),
        );
      }, 150);
    };
    const frame = requestAnimationFrame(() => {
      const y = readScrollMap()[key()];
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
