import { Show, children, omit } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";

export type PanelState = "default" | "active" | "alert";

export interface PanelProps extends JSX.HTMLAttributes<HTMLElement> {
  /** The legend in the band. Without it or `meta` the panel has no band. */
  label?: string;
  /** At the right of the band: a count, a status flag, a button. */
  meta?: JSX.Element;
  /** Emphasis, carried by the frame's colour (`active` = info, `alert` = alert), so a
   *  change of state shifts no layout. */
  state?: PanelState;
  /** No body padding, for rows that run edge to edge. They pay the band's own gutter,
   *  12px, or 8px when `dense`. */
  flush?: boolean;
  /** The body fills the height left under the band. Pair it with a height in `class`. */
  fill?: boolean;
  /** With `fill`, the body scrolls under the band once the panel is as tall as it may be. */
  scroll?: boolean;
  /** The transcript's and docks' tighter band. */
  dense?: boolean;
}

const stateRule: Record<PanelState, string> = {
  default: "border-line",
  active: "border-info",
  alert: "border-alert",
};

/** A ruled box under a banded legend (§10.2): square, hairline, no shadow. Never put one
 *  inside another, so bands never nest. */
export function Panel(props: PanelProps): JSX.Element {
  const rest = omit(
    props,
    "label",
    "meta",
    "state",
    "flush",
    "fill",
    "scroll",
    "dense",
    "class",
    "children",
  );
  // Resolved once: reading a slot prop twice builds it twice.
  const meta = children(() => props.meta);
  return (
    <section
      class={cx(
        "border bg-surface",
        stateRule[props.state ?? "default"],
        props.fill && "flex flex-col",
        props.class,
      )}
      {...rest}
    >
      <Show when={props.label || meta()}>
        <header
          class={cx(
            "flex shrink-0 items-center gap-3 border-b border-line bg-raised",
            props.dense ? "min-h-6 px-2 py-0.5" : "min-h-8 px-3 py-0.5",
          )}
        >
          <Show when={props.label}>
            <Text variant="plate" tone="default" truncate>
              {props.label}
            </Text>
          </Show>
          <Show when={meta()}>
            <div class="ml-auto flex min-w-0 items-center gap-2">{meta()}</div>
          </Show>
        </header>
      </Show>
      <div
        class={cx(
          !props.flush && (props.dense ? "p-1" : "p-3"),
          props.fill && "min-h-0 flex-1",
          props.scroll && "scrollbar-thin overflow-y-auto",
        )}
      >
        {props.children}
      </div>
    </section>
  );
}
