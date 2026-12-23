import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { plural } from "~/lib/format";

export interface DiffBarProps {
  added: number;
  removed: number;
  class?: string;
}

/** What `DiffBar` is called by a screen reader; a zero side is left out. */
export function diffBarLabel(added: number, removed: number): string {
  if (!removed) return `${plural(added, "line")} added`;
  if (!added) return `${plural(removed, "line")} removed`;
  return `${plural(added, "line")} added, ${removed} removed`;
}

/** A split bar that gives way to its numbers on hover, keyboard focus of the control
 *  around it, or where nothing can hover. The numbers size the cell, so nothing moves. */
export function DiffBar(props: DiffBarProps): JSX.Element {
  return (
    <Show when={props.added + props.removed > 0}>
      <span
        role="img"
        aria-label={diffBarLabel(props.added, props.removed)}
        data-diff-bar=""
        class={cx("group/diff inline-grid shrink-0 items-center", props.class)}
      >
        <span class="invisible col-start-1 row-start-1 flex gap-[1ch] font-mono text-micro whitespace-nowrap tabular-nums in-focus-visible:visible group-hover/diff:visible no-hover:visible">
          <Show when={props.added > 0}>
            <span class="text-nominal">+{props.added}</span>
          </Show>
          <Show when={props.removed > 0}>
            <span class="text-alert">−{props.removed}</span>
          </Show>
        </span>
        <span class="col-start-1 row-start-1 flex h-2 gap-px in-focus-visible:invisible group-hover/diff:invisible no-hover:invisible">
          <Show when={props.added > 0}>
            <span
              class="min-w-0.5 basis-0 bg-nominal"
              style={{ "flex-grow": props.added }}
            />
          </Show>
          <Show when={props.removed > 0}>
            <span
              class="min-w-0.5 basis-0 bg-alert"
              style={{ "flex-grow": props.removed }}
            />
          </Show>
        </span>
      </span>
    </Show>
  );
}
