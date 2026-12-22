import { Show, children, omit } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import type { IconName } from "../icons/registry";
import { Icon } from "../primitives/Icon";

/** One cell's box, shared with the picker triggers that sit in a `StatusBar` so their
 *  height and gutter match. Tone changes cut rather than fade (§8), and the text is
 *  lowercase telemetry. */
export const STATUS_CELL_CLASS =
  "heph-status-cell flex h-6 items-center gap-1.5 overflow-hidden px-2.5 font-mono text-meta lowercase whitespace-nowrap transition-none";

/** Marks the cell that truncates before its neighbours do (a model id). */
export const STATUS_CELL_FLEXIBLE_CLASS = "heph-status-flexible";

/** A cell that acts: the text tone at rest, bright on a raised fill under the pointer.
 *  A disabled one drops to the mark tone — present, so the row doesn't reflow, and
 *  plainly not on offer. */
export const STATUS_CELL_ACTION_CLASS =
  "cursor-pointer hover:bg-raised hover:text-bright disabled:cursor-not-allowed disabled:text-mark disabled:hover:bg-transparent";

/** A resolved child that renders something — a declined `Show` resolves to nothing. */
const present = (child: unknown): boolean =>
  child !== null && child !== undefined && child !== false && child !== "";

export interface StatusBarProps {
  /** Cells from the left edge — what the next message *is* (attach, its level, its
   *  model). Each direct child is a cell and takes a hairline on its right. */
  start?: JSX.Element;
  /** Cells from the right edge — the state of the thread it goes into. Each direct
   *  child takes a hairline on its left. */
  end?: JSX.Element;
  /** How the bar meets what is around it.
   *
   *  `joined` (default) is the underside of a bordered unit: a `line-strong` rule on
   *  top only, the unit's own frame closing the other three sides. `box` is a bar
   *  standing on its own — the same rule on all four sides — for when the unit it
   *  belongs to has given up its slot (the composer, while the approval dock holds it). */
  edge?: "joined" | "box" | "block";
  /** `ruled` (default): `line` hairlines between cells, the text tone. `recede`: a
   *  sunken fill, no dividers, dim mono at a 28px row that comes up to the text tone
   *  only while the pointer or focus is in the strip — for a strip that should sit
   *  *behind* what it serves (the composer's, the rail's). Its rules are `line`
   *  hairlines rather than `line-strong`, and `block` draws one above and below. */
  variant?: "ruled" | "recede";
  /** Keep the bar to one row: the start cells truncate instead of the row wrapping, the
   *  flexible one (a picker) first. The end cells keep their width. */
  nowrap?: boolean;
  class?: string;
}

/**
 * A one-line strip of control and readout cells, such as the composer's status bar (§7).
 * Cells never overlap: the end group wraps to its own right-aligned line, or with `nowrap`
 * the start cells truncate.
 */
export function StatusBar(props: StatusBarProps): JSX.Element {
  const wrap = () => (props.nowrap ? "flex-nowrap" : "flex-wrap");
  const recede = () => props.variant === "recede";
  const rule = () => (recede() ? "border-line" : "border-line-strong");
  const edgeClass = () =>
    props.edge === "box"
      ? "border"
      : props.edge === "block"
        ? "border-y"
        : "border-t";
  // Each slot resolved once: a JSX prop is a getter that rebuilds its elements on every
  // read, and a group tested for emptiness and then rendered would mount twice.
  const start = children(() => props.start);
  const end = children(() => props.end);
  // Counted, not truth-tested: a group of `Show`s that all declined resolves to an
  // empty array, which is truthy and would draw a group with nothing in it.
  const hasStart = () => start.toArray().some(present);
  const hasEnd = () => end.toArray().some(present);
  // Nothing in either group draws no bar at all — an empty frame is a line with
  // nothing to rule off.
  return (
    <Show when={hasStart() || hasEnd()}>
      <div
        class={cx(
          "flex items-stretch justify-between text-text",
          wrap(),
          edgeClass(),
          rule(),
          recede() && "heph-status-recede",
          props.class,
        )}
      >
        {/* The rules are set from the group onto its direct children, so a caller hands
          over plain cells and a cell never has to know which end of the bar it is at.
          A receding strip draws none: its cells are told apart by spacing alone. */}
        <Show when={hasStart()}>
          <div
            class={cx(
              "heph-status-start flex min-w-0 items-stretch",
              wrap(),
              recede() ? "flex-1" : "[&>*]:border-r [&>*]:border-line",
            )}
          >
            {start()}
          </div>
        </Show>
        <Show when={hasEnd()}>
          <div
            class={cx(
              "ml-auto flex min-w-0 items-stretch justify-end",
              wrap(),
              props.nowrap && "shrink-0",
              !recede() && "[&>*]:border-l [&>*]:border-line",
            )}
          >
            {end()}
          </div>
        </Show>
      </div>
    </Show>
  );
}

export interface StatusCellProps extends Omit<
  JSX.ButtonHTMLAttributes<HTMLButtonElement>,
  "type"
> {
  /** Makes the cell a button. Without it the cell is a plain readout. */
  onClick?: JSX.EventHandler<HTMLButtonElement, MouseEvent>;
  /** Brightens the resting tone — for a cell whose panel is open, or whose value is
   *  live. Brightness carries the state, never hue (§5). */
  active?: boolean;
  class?: string;
  children: JSX.Element;
}

export interface StatusFieldProps {
  value: string;
  onInput: (value: string) => void;
  placeholder: string;
  "aria-label": string;
  /** A glyph at the head of the cell. */
  leading?: IconName;
  /** The key that focuses the field, shown dim at its end (`/`). Binding it is the
   *  caller's. */
  kbd?: string;
  /** Escape in the field. */
  onEscape?: () => void;
  ref?: (el: HTMLInputElement) => void;
  class?: string;
}

/** A text field as a cell of a `StatusBar` — the rail's search. It takes the room the
 *  start group has left, in the cell's own mono at the cell's height, with no box of its
 *  own: the strip is already the control. */
export function StatusField(props: StatusFieldProps): JSX.Element {
  return (
    <label
      class={cx(STATUS_CELL_CLASS, "min-w-0 flex-1 cursor-text", props.class)}
    >
      <Show when={props.leading}>
        {(name) => <Icon name={name()} size={16} class="shrink-0" />}
      </Show>
      <input
        ref={(el) => props.ref?.(el)}
        type="text"
        value={props.value}
        placeholder={props.placeholder}
        aria-label={props["aria-label"]}
        onInput={(e) => props.onInput(e.currentTarget.value)}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          e.preventDefault();
          props.onEscape?.();
        }}
        class="min-w-0 flex-1 bg-transparent font-mono text-meta normal-case outline-none"
      />
      <Show when={props.kbd}>
        {(k) => (
          <kbd aria-hidden="true" class="shrink-0 font-mono">
            {k()}
          </kbd>
        )}
      </Show>
    </label>
  );
}

/** One cell of a `StatusBar`: a readout, or — given `onClick` — a button that reads
 *  like one until it is pointed at. */
export function StatusCell(props: StatusCellProps): JSX.Element {
  const rest = omit(props, "onClick", "active", "class", "children");
  const resolved = children(() => props.children);
  // Bare text is a flex item with no box of its own to end in an ellipsis.
  const content = (): JSX.Element => {
    const child = resolved();
    return typeof child === "string" ? (
      <span class="truncate">{child}</span>
    ) : (
      child
    );
  };
  return (
    <Show
      when={props.onClick}
      fallback={
        <span class={cx(STATUS_CELL_CLASS, props.class)}>{content()}</span>
      }
    >
      <button
        type="button"
        class={cx(
          STATUS_CELL_CLASS,
          STATUS_CELL_ACTION_CLASS,
          // One tone class or the other, never both: two `text-*` utilities on one
          // node resolve by stylesheet order, not by which was meant.
          props.active ? "bg-raised text-bright" : "text-text",
          props.class,
        )}
        onClick={(e) => props.onClick?.(e)}
        {...rest}
      >
        {content()}
      </button>
    </Show>
  );
}
