import { Show } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import {
  dismissal,
  InDialog,
  useOverlay,
  type DismissProps,
} from "../useOverlay";
import { ConstructionReveal } from "./ConstructionReveal";

/** The X is the caller's to draw, and closes through `discardThen` when there are unsaved
 *  edits to ask about. */
export interface FramedOverlayProps extends DismissProps {
  open: boolean;
  /** Sizing for the dialog itself — width, max-width, height. Layout glue only;
   *  never a `bg-*`, see the note on the backdrop root below. */
  class?: string;
  /** Layout glue for the element holding the children, between the frame and the
   *  content — where a caller laying its children out with flex puts that flex. */
  contentClass?: string;
  /** Id of the element naming this dialog, for `aria-labelledby`. */
  labelledBy?: string;
  /** Which corner the frame is drawn from. Default `top-left`: a centered overlay
   *  belongs to the page rather than to an edge, and the reading order starts
   *  there. The View passes `top-right` because it arrives from that screen edge. */
  origin?: "top-right" | "top-left";
  children: JSX.Element;
}

/**
 * A centered overlay that builds its own frame: `ConstructionReveal`, pinned to the middle
 * of the viewport over a dimmed page.
 *
 * Four constraints fail silently when broken — the page still renders, but the glass stops
 * being glass or the backdrop stops taking clicks:
 *
 * - The backdrop is a sibling of the reveal, never its parent as in `Modal`. A fading
 *   ancestor becomes the backdrop root, and `.heph-glass` then blurs nothing.
 * - The dialog carries no fill. The frosted surface is the region the reveal draws, so
 *   anything inside is `Panel bare`.
 * - The centering layer spans the viewport but takes no clicks, or it would cover the
 *   backdrop.
 * - Centering goes on that layer and the reveal is sized to the dialog, since the frame is
 *   drawn on the reveal's own wrapper.
 */
export function FramedOverlay(props: FramedOverlayProps): JSX.Element {
  let panel: HTMLDivElement | undefined;
  const overlay = useOverlay({
    open: () => props.open,
    dialog: true,
    root: () => panel,
    onDismiss: dismissal(props),
  });

  return (
    <Portal>
      {/* Gated on `open`, unlike the reveal, which stays to play its exit: the page must
          not stay dimmed while the frame is taken apart. */}
      <Show when={props.open}>
        <div
          class="heph-fade-in fixed inset-0 z-50 bg-bg/70"
          aria-hidden="true"
          {...overlay.backdrop}
        />
      </Show>
      {/* Always mounted: gating it would tear the reveal out before its exit. */}
      <div class="pointer-events-none fixed inset-0 z-50 grid place-items-center p-6">
        <ConstructionReveal
          when={props.open}
          origin={props.origin ?? "top-left"}
          class={cx(
            "pointer-events-auto flex max-h-[85vh] min-h-0 w-full flex-col",
            props.class,
          )}
          contentClass={cx("flex min-h-0 flex-1 flex-col", props.contentClass)}
        >
          <div
            ref={(el) => {
              panel = el;
            }}
            role="dialog"
            aria-modal="true"
            aria-labelledby={props.labelledBy}
            tabindex={-1}
            class="flex min-h-0 flex-1 flex-col outline-none"
          >
            <InDialog value={true}>{props.children}</InDialog>
          </div>
        </ConstructionReveal>
      </div>
    </Portal>
  );
}
