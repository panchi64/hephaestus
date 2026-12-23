/** Things arriving one after another, as if they were being read out (design §8). */

/** The usual gap between one start and the next. */
const STEP_MS = 24;
/** `--motion-stage`: the last one in view has started by then, however many there are. */
const BUDGET_MS = 320;
/** Long enough after a start for its last phase, the readout, to have landed. */
const SETTLE_MS = 300;

/** One element's place in a sequence. */
export interface SequenceItem {
  el: HTMLElement;
  /** How it arrives: the value of `data-arriving` its stylesheet reads. */
  as: string;
  /** Starts taken up before the next item. Default 1; 0 shares the next item's start. */
  slots?: number;
}

/** When each item starts, in ms. `visible` is how many of them are in view: a long run
 *  tightens its step to fit the budget, and everything past the last one in view starts
 *  with it. */
export function sequenceStarts(
  slots: readonly number[],
  visible: number,
): number[] {
  let next = 0;
  const places = slots.map((n) => {
    const at = next;
    next += n;
    return at;
  });
  const last = places[Math.min(visible, places.length) - 1] ?? 0;
  const step = last * STEP_MS > BUDGET_MS ? BUDGET_MS / last : STEP_MS;
  return places.map((at) => Math.round(Math.min(at, last) * step));
}

/** Plays `items`, in the order given, by marking each with `data-arriving` and its start
 *  (`--arrive-at`) until it has landed. The marks only ever change paint, so nothing moves
 *  and every item takes clicks and keys from the first frame. Called before the elements'
 *  first paint. On a hidden tab or under reduced motion they are simply there. */
export function playSequence(
  items: readonly SequenceItem[],
  scroller: HTMLElement,
): void {
  if (items.length === 0 || document.hidden) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const view = scroller.getBoundingClientRect();
  const tops = items.map(({ el }) => el.getBoundingClientRect().top);
  const visible = tops.filter((top) => top < view.bottom).length;
  // Past a screenful below the fold a scroll can't get there in time to see it arrive.
  const played = items.filter((_, i) => tops[i]! < view.bottom + view.height);
  const starts = sequenceStarts(
    played.map(({ slots }) => slots ?? 1),
    visible,
  );
  played.forEach(({ el, as }, i) => {
    el.style.setProperty("--arrive-at", `${starts[i]}ms`);
    el.dataset.arriving = as;
  });
  setTimeout(
    () => {
      for (const { el } of played) {
        delete el.dataset.arriving;
        el.style.removeProperty("--arrive-at");
      }
    },
    (starts.at(-1) ?? 0) + SETTLE_MS,
  );
}
