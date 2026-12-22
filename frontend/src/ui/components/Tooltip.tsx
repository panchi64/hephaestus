import { Show, createSignal, onSettled } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { computeTipPosition, type TipSide } from "./tooltipPlacement";

interface TipProps {
  /** Tooltip text. */
  label: string;
  /** Edge to place the tip. Default top — flipped to the opposite edge when that
   *  side has no room. */
  side?: TipSide;
  /** Hover-intent delay before the tip shows, in ms. Default 0 (instant). */
  delay?: number;
}

export interface TooltipProps extends TipProps {
  class?: string;
  children: JSX.Element;
}

/* A tooltip explains something to the operator, so it is the interface voice
   (§2): sans, sentence case, on a raised surface with the shadow's own hairline
   rather than a border of its own. A sentence wraps at `max-w`, and `break-words`
   catches an unbroken token (a path, a model id) wider than that. */
const tipChrome =
  "pointer-events-none max-w-64 bg-raised px-2 py-1 text-label font-sans whitespace-normal break-words text-bright shadow-1";

/** The tip alone, bound to an element that already exists. For a control that can't take
 *  `Tooltip`'s wrapper without changing how it sits in its parent.
 *
 *  Portaled to `document.body` and positioned `fixed`, so no scrolling or
 *  `overflow-hidden` ancestor clips it, then flipped and clamped to the viewport. */
export function AnchoredTip(
  props: TipProps & { anchor: () => HTMLElement | null | undefined },
): JSX.Element {
  let tipRef: HTMLSpanElement | undefined;
  let timer: number | undefined;
  const [shown, setShown] = createSignal(false);
  const [pos, setPos] = createSignal<{ top: number; left: number } | null>(
    null,
  );

  const measure = (): void => {
    const anchor = props.anchor();
    if (!anchor) return;
    // Before the tip has rendered there is no size to centre or flip on, so the
    // first pass places it from a zero box and the tip's own mount corrects it —
    // while `visibility` still hides it, so the correction is never seen.
    const tip = tipRef?.getBoundingClientRect() ?? null;
    setPos(
      computeTipPosition({
        anchor: anchor.getBoundingClientRect(),
        tip: tip && { width: tip.width, height: tip.height },
        viewport: { width: window.innerWidth, height: window.innerHeight },
        side: props.side,
      }),
    );
  };

  const open = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      setShown(true);
      measure();
    }, props.delay ?? 0);
  };
  const close = () => {
    window.clearTimeout(timer);
    setShown(false);
    setPos(null);
  };

  // A click focuses its target too; only keyboard focus may open the tip, or a
  // clicked nav link re-arms it and the tip sits over the page it opened.
  const openOnKeyboardFocus = (event: FocusEvent) => {
    if (
      event.target instanceof Element &&
      event.target.matches(":focus-visible")
    ) {
      open();
    }
  };
  const closeOnEscape = (event: KeyboardEvent) => {
    if (event.key === "Escape") close();
  };

  onSettled(() => {
    const anchor = props.anchor();
    if (!anchor) return;
    const bound = new AbortController();
    const { signal } = bound;
    anchor.addEventListener("mouseenter", open, { signal });
    anchor.addEventListener("mouseleave", close, { signal });
    anchor.addEventListener("pointerdown", close, { signal });
    anchor.addEventListener("keydown", closeOnEscape, { signal });
    anchor.addEventListener("focusin", openOnKeyboardFocus, { signal });
    anchor.addEventListener("focusout", close, { signal });
    return () => {
      bound.abort();
      window.clearTimeout(timer);
    };
  });

  return (
    <Show when={shown()}>
      <Portal>
        <span
          ref={(el) => {
            tipRef = el;
            // Measure once the tip exists, before paint, so it never visibly
            // jumps from the provisional position to the placed one.
            queueMicrotask(measure);
          }}
          role="tooltip"
          class={cx(tipChrome, "fixed z-50")}
          style={{
            top: `${pos()?.top ?? 0}px`,
            left: `${pos()?.left ?? 0}px`,
            // Until the first real measure lands the tip would flash at 0,0.
            visibility: pos() ? "visible" : "hidden",
          }}
        >
          {props.label}
        </span>
      </Portal>
    </Show>
  );
}

/** Hover/focus tooltip around its children. */
export function Tooltip(props: TooltipProps): JSX.Element {
  let ref: HTMLSpanElement | undefined;
  return (
    <span ref={ref} class={cx("relative inline-flex", props.class)}>
      {props.children}
      <AnchoredTip
        anchor={() => ref}
        label={props.label}
        side={props.side}
        delay={props.delay}
      />
    </span>
  );
}
