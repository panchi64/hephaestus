import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";

export interface ListGroupHeaderProps {
  label: string;
  /** `micro` (default): the dim micro heading of a grouped option list. `plate`: the
   *  console register's plate — mono uppercase, a count, and a hairline running out to
   *  the edge — for the rail's groups. `section`: the plate one step brighter and
   *  without the hairline, heading a whole list (`RECENTS · 24`) with an `aside` at its
   *  right end. */
  variant?: "micro" | "plate" | "section";
  /** How many rows the heading names. Plate variants only. */
  count?: number;
  /** Something at the heading's right end — a filter, a toggle. Plate variants only. */
  aside?: JSX.Element;
  class?: string;
}

/** The heading that names a run of rows inside a list — a grouped option list, a rail
 *  group. Not a `Panel`: it sits *within* one scroll body between two runs of rows, so
 *  it carries no ground of its own. */
export function ListGroupHeader(props: ListGroupHeaderProps): JSX.Element {
  return (
    <Show
      when={props.variant === "plate" || props.variant === "section"}
      fallback={
        <div class={cx("px-3 pb-0.5 pt-1.5", props.class)}>
          <Text variant="micro" tone="dim">
            {props.label}
          </Text>
        </div>
      }
    >
      <div
        class={cx("heph-list-plate", props.class)}
        data-rule={props.variant === "plate" ? "" : undefined}
        data-tone={props.variant === "section" ? "section" : undefined}
      >
        <span class="heph-list-plate-label shrink-0">{props.label}</span>
        <Show when={props.count !== undefined}>
          <Show when={props.variant === "section"}>
            <span aria-hidden="true">·</span>
          </Show>
          <span class="heph-list-plate-count">{props.count}</span>
        </Show>
        <Show when={props.aside}>
          <span class="heph-list-plate-aside">{props.aside}</span>
        </Show>
      </div>
    </Show>
  );
}
