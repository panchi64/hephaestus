/** Where Tab goes when focus is held inside a set of regions. */

const TABBABLE = [
  "a[href]",
  "button",
  "input",
  "select",
  "textarea",
  "summary",
  "iframe",
  "[tabindex]",
  "[contenteditable]",
]
  .map((selector) => `${selector}:not(:disabled)`)
  .join(",");

/** The elements in `root` that Tab stops on, in document order. */
export function tabbable(root: HTMLElement | undefined): HTMLElement[] {
  if (!root) return [];
  return [...root.querySelectorAll<HTMLElement>(TABBABLE)].filter(
    (el) =>
      el.tabIndex >= 0 && el.checkVisibility({ visibilityProperty: true }),
  );
}

/** The next stop from `active`, wrapping across `regions`. `"native"` when the browser's
 *  own Tab already stays inside, `undefined` when there is nowhere to go. */
export function step<T>(
  regions: readonly (readonly T[])[],
  active: T | null,
  back: boolean,
): T | "native" | undefined {
  const stops = regions.flatMap((els, region) =>
    els.map((el) => ({ el, region })),
  );
  if (stops.length === 0) return undefined;
  const from = stops.findIndex((stop) => stop.el === active);
  if (from < 0) return stops.at(back ? -1 : 0)?.el;
  const to = from + (back ? -1 : 1);
  if (stops[to] && stops[to].region === stops[from]?.region) return "native";
  return stops.at(to % stops.length)?.el;
}
