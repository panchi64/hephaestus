/** Which overlay is on top, and what the keyboard does to it. */

import { composing } from "./composing";
import { step, tabbable } from "./tabOrder";

export interface OverlayEntry {
  /** A dialog holds Tab focus and can submit. A popover does neither. */
  dialog: boolean;
  /** The overlay's own box, absent until it has rendered. */
  root: () => HTMLElement | undefined;
  /** Esc reached this overlay. */
  dismiss: () => void;
  /** ⌘/Ctrl+Enter, or Enter in a single-line field. Absent when there is nothing to submit. */
  submit?: () => (() => void) | undefined;
}

export interface OverlayStack {
  /** Puts an overlay on top; the returned function takes it off. */
  push: (entry: OverlayEntry) => () => void;
  isTop: (entry: OverlayEntry) => boolean;
  top: () => OverlayEntry | undefined;
  /** Whether a dialog is open that `el` is not part of; without one, whether any is. */
  covers: (el?: Element | null) => boolean;
  onKeyDown: (e: KeyboardEvent) => void;
}

const NOT_TYPED_IN = new Set([
  "button",
  "checkbox",
  "color",
  "file",
  "image",
  "radio",
  "range",
  "reset",
  "submit",
]);

/** Whether a keydown asks the dialog to submit. */
export function isSubmitKey(e: KeyboardEvent): boolean {
  if (e.key !== "Enter" || e.shiftKey || e.altKey || e.repeat) return false;
  if (e.metaKey || e.ctrlKey) return true;
  const target = e.target as Partial<HTMLInputElement> | null;
  return (
    target?.tagName === "INPUT" && !NOT_TYPED_IN.has(target.type ?? "text")
  );
}

export function createOverlayStack(): OverlayStack {
  const entries: OverlayEntry[] = [];
  const top = (): OverlayEntry | undefined => entries.at(-1);

  /** Tab stays inside the topmost dialog and whatever is open over it. A popover is
   *  portalled apart from its dialog, so each one is a region of its own. */
  const trapTab = (e: KeyboardEvent): void => {
    const from = entries.findLastIndex((entry) => entry.dialog);
    if (from < 0) return;
    const regions = entries.slice(from).map((entry) => tabbable(entry.root()));
    const move = step(
      regions,
      document.activeElement as HTMLElement | null,
      e.shiftKey,
    );
    if (move === "native") return;
    e.preventDefault();
    move?.focus();
  };

  const submitTop = (e: KeyboardEvent, entry: OverlayEntry): void => {
    const root = entry.root();
    const target = e.target as Node | null;
    if (target !== document.body && !root?.contains(target)) return;
    // The held Enter that opened the dialog would otherwise press its focused button.
    if (e.repeat && (target as Partial<Element>).tagName === "BUTTON") {
      e.preventDefault();
      return;
    }
    const submit = entry.submit?.();
    if (!submit || !isSubmitKey(e)) return;
    e.preventDefault();
    submit();
  };

  return {
    push(entry) {
      entries.push(entry);
      return () => {
        const at = entries.indexOf(entry);
        if (at >= 0) entries.splice(at, 1);
      };
    },
    isTop: (entry) => top() === entry,
    top,
    covers: (el) => {
      const dialog = entries.findLast((entry) => entry.dialog);
      return dialog !== undefined && !(el && dialog.root()?.contains(el));
    },
    onKeyDown(e) {
      const entry = top();
      if (!entry || e.defaultPrevented || composing(e)) return;
      if (e.key === "Escape") {
        // Prevented even when the overlay stays, so the page behind never takes the key.
        e.preventDefault();
        if (!e.repeat) entry.dismiss();
      } else if (e.key === "Tab") trapTab(e);
      else if (e.key === "Enter" && entry.dialog) submitTop(e, entry);
    },
  };
}

export const overlays = createOverlayStack();

/** Whether a dialog, drawer, menu, popover or lightbox is open. A key handler of the page's
 *  own that would act behind one checks this, or `defaultPrevented`, and stands down;
 *  `~/lib/keymap` does so for its bindings. */
export const isOverlayOpen = (): boolean => overlays.top() !== undefined;

/** Focuses an element for the page rather than for a press of the operator's (a thread
 *  loading, a run ending). It never takes focus out of a dialog open over the element. */
export function focusUncovered(
  element: () => HTMLElement | null | undefined,
): void {
  // After this flush, so a dialog closing in it no longer counts.
  queueMicrotask(() => {
    const el = element();
    if (el && !overlays.covers(el)) el.focus();
  });
}

// Bound at import, ahead of `lib/keymap`'s listener on the same node, so a key an overlay
// takes reaches the app's bindings already prevented.
if (typeof document !== "undefined")
  document.addEventListener("keydown", overlays.onKeyDown);
