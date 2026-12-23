import { Show, createEffect, createSignal, onSettled, untrack } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { useOverlay } from "../useOverlay";
import {
  computePlacement,
  type Placement,
  type Rect,
} from "./popoverPlacement";

export type PanelVariant = "default" | "console";

const PANEL_SURFACE: Record<PanelVariant, string> = {
  default: "heph-rise bg-surface shadow-2",
  console: "heph-rise border border-line-strong bg-surface shadow-2",
};

export interface PopoverApi {
  /** Reactive open-state accessor — call it (`open()`) in the trigger. */
  open: () => boolean;
  setOpen: (open: boolean) => void;
  close: () => void;
}

export interface PopoverProps {
  /** The clickable trigger; receives the open state + setters. */
  trigger: (api: PopoverApi) => JSX.Element;
  /** The floating panel contents; receives `close` to dismiss on select. */
  panel: (api: { close: () => void }) => JSX.Element;
  /** Horizontal alignment of the panel against the trigger. Default left. */
  align?: "left" | "right";
  /** Full-width field layout: the root fills its container and the panel spans the
   *  trigger's width (ignores `align`). Default inline/content. */
  block?: boolean;
  /** Extra classes for the panel (width, max-height, layout). */
  panelClass?: string;
  /** Positioning only, for a panel that brings its own frame (`ConstructionReveal`): a card
   *  around it would box the frame and put its shadow on the glass. */
  bare?: boolean;
  /** `console` is the square, ruled menu for a menu opened from a ruled strip. */
  variant?: PanelVariant;
  /** Fired on the closed→open edge only, so a caller can refresh what the panel is
   *  about to show. Not fired on close, and never twice for one opening. */
  onOpen?: () => void;
  class?: string;
}

/** Whether two placements would paint identically — the panel is positioned entirely
 *  from these four numbers. */
function samePlacement(a: Placement | null, b: Placement): boolean {
  return (
    a !== null &&
    a.top === b.top &&
    a.left === b.left &&
    a.clampHeight === b.clampHeight &&
    a.minWidth === b.minWidth &&
    a.maxWidth === b.maxWidth
  );
}

export interface FloatingPanelProps {
  /** Owned by the caller: `Popover` keeps a signal, a context menu derives it from its
   *  anchor. */
  open: () => boolean;
  /** Dismissal. Backdrop click and Escape both route through this. */
  onClose: () => void;
  /** The viewport rect to place against, re-read on every pass so the panel follows it
   *  through a scroll; null skips the pass. A zero-size rect (a cursor point) is legal. */
  anchor: () => Rect | null;
  /** The panel's contents, built lazily — a closed panel must not construct (or run
   *  the effects of) anything it isn't showing. */
  panel: () => JSX.Element;
  align?: "left" | "right";
  block?: boolean;
  panelClass?: string;
  bare?: boolean;
  variant?: PanelVariant;
  /** Right-click on the backdrop. Left unset it does nothing, which is what the
   *  dropdowns want; a context menu passes a handler that closes, so the operator's
   *  next right-click reaches the row underneath instead of the backdrop. */
  onBackdropContextMenu?: (e: MouseEvent) => void;
  /** Place the panel and nothing else: no backdrop, and not on the overlay stack. The
   *  caller owns dismissal. For a panel over a field still being typed into (the
   *  composer's `/` and `@` menus), where a backdrop would take the field's clicks and
   *  blur it, and where the field handles its own Escape. */
  passive?: boolean;
  /** Hold the panel to the anchor's width rather than letting its content set it —
   *  see `Placement.maxWidth`. For a panel that reads as an extension of a full-width
   *  field, not as a dropdown hanging off a narrow control. */
  fit?: boolean;
  /** Which side of the anchor to open on when both would do. Default `"below"`. */
  prefer?: "above" | "below";
}

/** The floating half of every overlay in the system: portal, click-out backdrop,
 *  Escape, and a panel kept placed against a moving anchor. `Popover` wraps it with a
 *  trigger and open state; `ContextMenu` drives it from a cursor point.
 *
 *  Portalled to `document.body` and positioned `fixed`, since a scroll container would clip
 *  it. It flips above the anchor when there is more room there and shifts to stay on
 *  screen, and is placed again on scroll, on resize and when its own content changes size,
 *  which would otherwise grow it off the bottom of the window. */
export function FloatingPanel(props: FloatingPanelProps): JSX.Element {
  let panelRef: HTMLDivElement | undefined;
  const [placement, setPlacement] = createSignal<Placement | null>(null);

  const measure = (): void => {
    const anchor = props.anchor();
    if (!anchor) return;
    // The natural height, so the inline `max-height` comes off first: measured through it,
    // the last pass's clamp would be dropped and reapplied on every other scroll.
    let panel: { width: number; height: number } | null = null;
    if (panelRef) {
      const restore = panelRef.style.maxHeight;
      panelRef.style.maxHeight = "";
      const rect = panelRef.getBoundingClientRect();
      panel = { width: rect.width, height: rect.height };
      panelRef.style.maxHeight = restore;
    }
    const next = computePlacement({
      anchor,
      panel,
      viewport: { width: window.innerWidth, height: window.innerHeight },
      align: props.align,
      block: props.block,
      fit: props.fit,
      prefer: props.prefer,
    });
    // An unchanged placement is not re-published. The panel's own size is watched
    // below, and applying a clamp *changes* that size — so a pass that concludes
    // nothing moved must end there rather than write an identical object and wake the
    // observer that called it.
    setPlacement((prev) => (samePlacement(prev, next) ? prev : next));
  };

  createEffect(
    () => {
      void [props.align, props.block, props.fit, props.prefer];
      return props.open();
    },
    (open) => {
      if (!open) {
        setPlacement(null);
        return;
      }
      untrack(measure);
      // Capture phase, since a scroll inside a container doesn't bubble to the window.
      window.addEventListener("scroll", measure, true);
      window.addEventListener("resize", measure);
      return () => {
        window.removeEventListener("scroll", measure, true);
        window.removeEventListener("resize", measure);
      };
    },
  );

  const overlay = useOverlay({
    open: () => props.open() && !props.passive,
    dialog: false,
    root: () => panelRef,
    onDismiss: () => props.onClose(),
  });

  return (
    <Show when={props.open()}>
      <Portal>
        <Show when={!props.passive}>
          {/* Level with the dialogs, so a menu opened inside one closes on a click
              anywhere in it instead of letting the click through. */}
          <div
            class="fixed inset-0 z-50"
            {...overlay.backdrop}
            onContextMenu={(e) => props.onBackdropContextMenu?.(e)}
          />
        </Show>
        <PopoverPanel
          ref={(el) => {
            panelRef = el;
          }}
          placement={placement()}
          panelClass={props.panelClass}
          bare={props.bare}
          variant={props.variant}
          onMeasure={measure}
        >
          {props.panel()}
        </PopoverPanel>
      </Portal>
    </Show>
  );
}

/** The dropdown shell shared by Menu, Select and Combobox: a trigger, its open state and a
 *  `FloatingPanel`. */
export function Popover(props: PopoverProps): JSX.Element {
  const [open, showPanel] = createSignal(false);
  // A plain copy, since a second call can come before the signal's write is read.
  let shown = false;
  const setOpen = (next: boolean): void => {
    const opening = next && !shown;
    shown = next;
    showPanel(next);
    // Called from the event and not an effect, so that it may read what it refreshes.
    if (opening) props.onOpen?.();
  };
  const close = () => setOpen(false);

  let triggerRef: HTMLDivElement | undefined;

  return (
    <div
      ref={triggerRef}
      class={cx(
        props.block ? "relative flex w-full" : "relative inline-flex",
        props.class,
      )}
    >
      {props.trigger({ open, setOpen, close })}
      <FloatingPanel
        open={open}
        onClose={close}
        anchor={() => triggerRef?.getBoundingClientRect() ?? null}
        align={props.align}
        block={props.block}
        panelClass={props.panelClass}
        bare={props.bare}
        variant={props.variant}
        panel={() => props.panel({ close })}
      />
    </div>
  );
}

/** Split out so `onSettled` fires once the panel element exists: the first measure runs
 *  without a height, and this one corrects it before paint. */
function PopoverPanel(props: {
  ref: (el: HTMLDivElement) => void;
  placement: Placement | null;
  panelClass?: string;
  bare?: boolean;
  variant?: PanelVariant;
  onMeasure: () => void;
  children: JSX.Element;
}): JSX.Element {
  let el: HTMLDivElement | undefined;
  onSettled(() => {
    props.onMeasure();
    const ro = new ResizeObserver(() => props.onMeasure());
    if (el) ro.observe(el);
    return () => ro.disconnect();
  });
  return (
    <div
      ref={(node) => {
        el = node;
        props.ref(node);
      }}
      class={cx(
        "fixed z-50",
        // A bare panel also drops the rise: it brings its own arrival, and two
        // entrance animations on nested elements read as a bounce.
        !props.bare && PANEL_SURFACE[props.variant ?? "default"],
        // Scrolling is added only when we actually clamp; Select already scrolls
        // itself and Combobox scrolls an inner element, and nesting a second
        // overflow-auto around either gives the panel two scrollbars.
        props.placement?.clampHeight != null &&
          "overflow-y-auto scrollbar-thin",
        props.panelClass,
      )}
      style={{
        top: `${props.placement?.top ?? 0}px`,
        left: `${props.placement?.left ?? 0}px`,
        "max-height":
          props.placement?.clampHeight != null
            ? `${props.placement.clampHeight}px`
            : undefined,
        // A floor, not a fixed width (see `Placement.minWidth`). It can only widen the
        // natural size, so it is safe to measure through, unlike max-height.
        "min-width": props.placement?.minWidth
          ? `${props.placement.minWidth}px`
          : undefined,
        // Safe to measure through: it comes from the anchor and viewport, never the panel,
        // and the flip and clamp need the height at this width.
        "max-width": props.placement
          ? `${props.placement.maxWidth}px`
          : undefined,
        // Until the first measure lands the panel would flash at 0,0 in the corner.
        visibility: props.placement ? "visible" : "hidden",
      }}
    >
      {props.children}
    </div>
  );
}
