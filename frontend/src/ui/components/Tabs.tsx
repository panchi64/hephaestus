import { children, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";

export interface TabItem {
  value: string;
  /** Usually a plain string; JSX for a tab that carries a glyph or a figure. */
  label: string | JSX.Element;
  /** The accessible name, where the label's own text doesn't say it in full. */
  name?: string;
  /** The element the tab shows. Its own id is this plus `-tab`, for `aria-labelledby`. */
  panelId?: string;
}

export interface TabsProps {
  items: TabItem[];
  value: string;
  onChange: (value: string) => void;
  onContextMenu?: (value: string, e: MouseEvent) => void;
  "aria-label"?: string;
  /** Tabs share the width equally and the strip becomes a ruled band: for a strip that
   *  is the boundary between a region's header and its content. */
  fill?: boolean;
  /** Tighter tabs, for a strip that holds many. */
  dense?: boolean;
  /** Tabs set edge to edge, for a strip of glyphs in a narrow panel. */
  tight?: boolean;
  /** Controls parked at the end of the strip, outside the tablist. */
  trailing?: JSX.Element;
  /** A filling strip's side inset; `md` matches a region whose rows sit at 12px. */
  gutter?: "sm" | "md";
  class?: string;
}

/** Horizontal tab strip. The selected tab lifts to `surface-raised` and is the only one
 *  at medium weight. One tab stop: the arrows, Home and End move the selection.
 *  A rule under the strip goes on it with no bottom padding, so the edge meets it. */
export function Tabs(props: TabsProps): JSX.Element {
  const trailing = children(() => props.trailing);
  let list: HTMLDivElement | undefined;

  const onKeyDown = (e: KeyboardEvent): void => {
    const { items } = props;
    const tabs = [
      ...(list?.querySelectorAll<HTMLElement>('[role="tab"]') ?? []),
    ];
    // From the focused tab, since a caller may decline to select the one moved to.
    const at = tabs.findIndex((tab) => tab === document.activeElement);
    const to =
      e.key === "ArrowRight"
        ? (at + 1) % items.length
        : e.key === "ArrowLeft"
          ? (at - 1 + items.length) % items.length
          : e.key === "Home"
            ? 0
            : e.key === "End"
              ? items.length - 1
              : -1;
    if (to < 0 || !items[to]) return;
    e.preventDefault();
    props.onChange(items[to].value);
    tabs[to]?.focus();
  };

  return (
    // `role="tablist"` may hold tabs and nothing else, so the trailing controls sit
    // beside it rather than in it.
    <div
      class={cx(
        "flex items-stretch",
        props.fill && "border-b border-line pt-1.5",
        props.fill && (props.gutter === "md" ? "px-3" : "px-2"),
        props.class,
      )}
    >
      <div
        ref={list}
        class={cx(
          "scrollbar-thin flex min-w-0 flex-1 items-stretch overflow-x-auto",
          !props.tight && "gap-1",
        )}
        role="tablist"
        aria-label={props["aria-label"]}
        onKeyDown={onKeyDown}
      >
        {/* Keyed by value, so a list rebuilt with fresh figures keeps its buttons, and
            the focus on them. */}
        <For each={props.items} keyed={(tab) => tab.value}>
          {(tab) => {
            const active = () => tab().value === props.value;
            return (
              <button
                type="button"
                role="tab"
                id={tab().panelId ? `${tab().panelId}-tab` : undefined}
                aria-controls={tab().panelId}
                aria-label={tab().name}
                aria-selected={active() ? "true" : "false"}
                tabindex={active() ? 0 : -1}
                onClick={() => props.onChange(tab().value)}
                onContextMenu={(e) =>
                  props.onContextMenu?.(tab().value, e as MouseEvent)
                }
                class={cx(
                  "py-2 text-label font-mono whitespace-nowrap",
                  "outline-none focus-visible:shadow-focus",
                  props.tight ? "px-1.5" : props.dense ? "px-2" : "px-3",
                  props.fill && "min-w-0 flex-1",
                  active()
                    ? "heph-selected-edge-b bg-raised text-bright font-medium"
                    : "font-normal text-dim hover:bg-raised hover:text-text",
                )}
              >
                {tab().label}
              </button>
            );
          }}
        </For>
      </div>
      {/* Resolved through `children()`: reading a slot prop twice builds it twice. */}
      <Show when={trailing()}>
        <div class="flex shrink-0 items-center gap-2 pl-2">{trailing()}</div>
      </Show>
    </div>
  );
}
