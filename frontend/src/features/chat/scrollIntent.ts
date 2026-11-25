import { onCleanup } from "solid-js";

/** A scroll this soon after the operator's last wheel, touch or key is theirs. Covers
 *  smooth keyboard scrolling, which keeps moving after the keydown. */
const INTENT_MS = 600;

/**
 * Watch a scroller for the operator's own input, answering whether a scroll happening
 * now is theirs: recent wheel, touch or key input, or a held pointer (a scrollbar drag).
 * Call inside a reactive owner; the listeners go with it.
 */
export function watchScrollIntent(el: HTMLElement): () => boolean {
  let lastInput = Number.NEGATIVE_INFINITY;
  let pointerHeld = false;
  const noteInput = () => {
    lastInput = performance.now();
  };
  const holdPointer = () => {
    pointerHeld = true;
  };
  const releasePointer = () => {
    pointerHeld = false;
  };
  const passive = { passive: true };
  el.addEventListener("wheel", noteInput, passive);
  el.addEventListener("touchmove", noteInput, passive);
  el.addEventListener("keydown", noteInput);
  el.addEventListener("pointerdown", holdPointer);
  window.addEventListener("pointerup", releasePointer);
  window.addEventListener("pointercancel", releasePointer);
  onCleanup(() => {
    el.removeEventListener("wheel", noteInput);
    el.removeEventListener("touchmove", noteInput);
    el.removeEventListener("keydown", noteInput);
    el.removeEventListener("pointerdown", holdPointer);
    window.removeEventListener("pointerup", releasePointer);
    window.removeEventListener("pointercancel", releasePointer);
  });
  return () => pointerHeld || performance.now() - lastInput < INTENT_MS;
}
