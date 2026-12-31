import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

/** ARIA's `aria-orientation`: which way the hairline runs, perpendicular to the drag. */
export type ResizeOrientation = "vertical" | "horizontal";

export interface ResizeHandleProps {
  /** Delta in px along the drag axis, positive right or down. */
  onResize: (delta: number) => void;
  /** Fired once when a drag or nudge settles; persist the size here. */
  onResizeEnd?: () => void;
  /** Fired on double-click or Enter to restore the default size. */
  onReset?: () => void;
  /** The size and its limits, for a screen reader to announce. */
  value?: number;
  min?: number;
  max?: number;
  /** Defaults to `vertical`. */
  orientation?: ResizeOrientation;
  "aria-label"?: string;
  /** `line` (default) draws the hairline at rest; `hover` hides it, for a handle beside a
   *  frame that would read as a doubled border (design §7). */
  divider?: "line" | "hover";
  class?: string;
}

/** A pane splitter, dragged or nudged with the arrow keys; no eased motion (design §8). */
export function ResizeHandle(props: ResizeHandleProps): JSX.Element {
  const STEP = 16;
  const vertical = (): boolean =>
    (props.orientation ?? "vertical") === "vertical";
  const axis = (e: { clientX: number; clientY: number }): number =>
    vertical() ? e.clientX : e.clientY;

  function onPointerDown(e: PointerEvent): void {
    e.preventDefault();
    const target = e.currentTarget as HTMLElement;
    let last = axis(e);
    target.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => {
      props.onResize(axis(ev) - last);
      last = axis(ev);
    };
    // A taken-away gesture fires `pointercancel` instead of `pointerup`.
    const up = () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", up);
      target.removeEventListener("pointercancel", up);
      props.onResizeEnd?.();
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", up);
    target.addEventListener("pointercancel", up);
  }
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Enter" && props.onReset) {
      e.preventDefault();
      props.onReset();
      return;
    }
    const [back, forward] = vertical()
      ? ["ArrowLeft", "ArrowRight"]
      : ["ArrowUp", "ArrowDown"];
    if (e.key === back) props.onResize(-STEP);
    else if (e.key === forward) props.onResize(STEP);
    else return;
    e.preventDefault();
    props.onResizeEnd?.();
  };
  return (
    <div
      role="separator"
      aria-orientation={vertical() ? "vertical" : "horizontal"}
      aria-label={props["aria-label"] ?? "Resize panel"}
      aria-valuenow={props.value}
      aria-valuemin={props.min}
      aria-valuemax={props.max}
      tabindex={0}
      onPointerDown={onPointerDown}
      onDblClick={() => props.onReset?.()}
      onKeyDown={onKeyDown}
      class={cx(
        // Over the pane after it, which the grab area reaches into. Not the one before,
        // whose scrollbar is right against the handle.
        "group relative z-10 shrink-0 touch-none select-none",
        "before:absolute before:content-['']",
        vertical()
          ? "w-1.5 cursor-col-resize before:inset-y-0 before:-right-1.5 before:left-0"
          : "h-1.5 cursor-row-resize before:inset-x-0 before:top-0 before:-bottom-1.5",
        props.class,
      )}
    >
      <span
        class={cx(
          "absolute transition-colors group-hover:bg-bright group-focus-visible:bg-bright",
          vertical()
            ? "inset-y-0 left-1/2 w-px -translate-x-1/2"
            : "inset-x-0 top-1/2 h-px -translate-y-1/2",
          props.divider === "hover" ? "bg-transparent" : "bg-line",
        )}
      />
    </div>
  );
}
