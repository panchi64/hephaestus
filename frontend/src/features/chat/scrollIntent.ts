/** A scroll this soon after the operator's last wheel, touch or key is theirs. Covers
 *  smooth keyboard scrolling, which keeps moving after the keydown. */
const INTENT_MS = 600;

export interface ScrollIntent {
  /** Whether a scroll happening now is the operator's. */
  operating: () => boolean;
  /** Remove the listeners. */
  disconnect: () => void;
}

/**
 * Watch a scroller for the operator's own input, answering whether a scroll happening
 * now is theirs: recent wheel, touch or key input, or a held pointer (a scrollbar drag).
 * The caller owns the listeners and must `disconnect` them.
 */
export function watchScrollIntent(el: HTMLElement): ScrollIntent {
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
  return {
    operating: () => pointerHeld || performance.now() - lastInput < INTENT_MS,
    disconnect: () => {
      el.removeEventListener("wheel", noteInput);
      el.removeEventListener("touchmove", noteInput);
      el.removeEventListener("keydown", noteInput);
      el.removeEventListener("pointerdown", holdPointer);
      window.removeEventListener("pointerup", releasePointer);
      window.removeEventListener("pointercancel", releasePointer);
    },
  };
}
