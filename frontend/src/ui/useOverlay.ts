import { createContext, createEffect, createMemo } from "solid-js";
import { overlays, type OverlayEntry } from "./overlayStack";
import { discardThen } from "./discard";

/** Whether this subtree is inside a dialog-type overlay rather than the page. */
export const InDialog = createContext(false);

/** How an overlay may be closed, shared by `Modal`, `Drawer` and `FramedOverlay`. */
export interface DismissProps {
  onClose: () => void;
  /** There are unsaved edits: Esc, the backdrop and the X ask before closing. A Cancel
   *  button of the caller's own asks through `discardThen`. Required, so a form can't
   *  forget it; `false` where nothing can be typed. */
  dirty: boolean;
  /** `false` when only a button of the caller's own may close it: Esc and the backdrop do
   *  nothing, and there is no X. */
  dismissible?: boolean;
}

/** The close every route out of a dialog goes through, except the caller's own buttons. */
export function dismissal(props: DismissProps): () => void {
  return () => {
    if (props.dismissible === false) return;
    void discardThen(props.dirty, props.onClose);
  };
}

export interface OverlayOptions {
  open: () => boolean;
  /** See `OverlayEntry.dialog`. A dialog also takes focus when it opens. */
  dialog: boolean;
  root: () => HTMLElement | undefined;
  onDismiss: () => void;
  onSubmit?: () => (() => void) | undefined;
}

export interface Overlay {
  isTop: () => boolean;
  /** Spread on the backdrop. A press that began inside the dialog, such as a text
   *  selection dragged out of it, does not count as a click on the backdrop. */
  backdrop: {
    onPointerDown: (e: PointerEvent) => void;
    onClick: (e: MouseEvent) => void;
  };
}

/** What each overlay box that has closed was opened from, so a dialog opened from a menu
 *  item, itself gone by then, returns focus to the menu's trigger. */
const openedFrom = new WeakMap<Element, Element[]>();

/** An element and what it was inside, which can't be read once it is removed. */
function pathTo(el: Element | null): Element[] {
  const path: Element[] = [];
  for (let at = el; at; at = at.parentElement) path.push(at);
  return path;
}

/** Where focus goes when an overlay closes: the element it came from, or, once that is
 *  gone, what the closed overlay that held it was opened from. */
function returnTarget(path: Element[]): HTMLElement | undefined {
  const top = overlays.top()?.root();
  const crossed = new Set<Element>();
  let at = path;
  while (at.length > 0 && !at[0].isConnected) {
    if (top && at.includes(top)) return top;
    const box = at.find((el) => openedFrom.has(el) && !crossed.has(el));
    if (!box) return top;
    crossed.add(box);
    at = openedFrom.get(box) ?? [];
  }
  const el = at[0];
  return el instanceof HTMLElement && el !== document.body ? el : top;
}

function focusInside(root: HTMLElement | undefined): void {
  if (!root || root.contains(document.activeElement)) return;
  const wanted = root.querySelector<HTMLElement>("[autofocus]:not(:disabled)");
  (wanted ?? root).focus({ preventScroll: true });
}

/** Registers an overlay with the stack while it is open, and returns focus when it closes. */
export function useOverlay(options: OverlayOptions): Overlay {
  const entry: OverlayEntry = {
    dialog: options.dialog,
    root: options.root,
    dismiss: options.onDismiss,
    submit: options.onSubmit,
  };
  const isOpen = createMemo(() => options.open());

  createEffect(
    // Read while computing, before anything inside the overlay can take focus.
    () => (isOpen() ? { from: pathTo(document.activeElement) } : null),
    (opened) => {
      if (!opened) return;
      const remove = overlays.push(entry);
      if (options.dialog)
        queueMicrotask(() => {
          if (overlays.isTop(entry)) focusInside(options.root());
        });
      return () => {
        const wasTop = overlays.isTop(entry);
        remove();
        const root = options.root();
        if (root) openedFrom.set(root, opened.from);
        const active = document.activeElement;
        const held =
          !active || active === document.body || root?.contains(active);
        if (wasTop && held)
          returnTarget(opened.from)?.focus({ preventScroll: true });
      };
    },
  );

  let pressedInside = false;
  return {
    isTop: () => overlays.isTop(entry),
    backdrop: {
      onPointerDown: (e) => {
        pressedInside = e.target !== e.currentTarget;
      },
      onClick: (e) => {
        // A portal's clicks bubble to its owner's parents, which are not under it.
        e.stopPropagation();
        const inside = pressedInside || e.target !== e.currentTarget;
        pressedInside = false;
        if (!inside && overlays.isTop(entry)) options.onDismiss();
      },
    },
  };
}
