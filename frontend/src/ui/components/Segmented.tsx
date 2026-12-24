import { For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Icon } from "../primitives/Icon";
import type { IconName } from "../icons/registry";
import { Tooltip } from "./Tooltip";

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  icon?: IconName;
  /** Hover/focus explanation of what picking this does. */
  description?: string;
  /** The tooltip, when it should say more than `description` — a shortcut. */
  hint?: string;
}

export interface SegmentedProps<T extends string> {
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  /** Required: a radiogroup with no name is a set of buttons to a screen
   *  reader. */
  "aria-label": string;
  /** Segments share the width equally. Default on; pass `false` to size them by their
   *  labels. */
  fill?: boolean;
  class?: string;
}

/** Mutually exclusive choices (§10.8), a `radiogroup` rather than `Tabs` as it picks a value.
 *  The picked segment is inverted, never the accent: it may be choosing the accent. */
export function Segmented<T extends string>(
  props: SegmentedProps<T>,
): JSX.Element {
  const fills = (): boolean => props.fill !== false;

  const move = (step: number): void => {
    const items = props.options;
    if (items.length === 0) return;
    const at = items.findIndex((o) => o.value === props.value);
    const next = items[(at + step + items.length) % items.length];
    props.onChange(next.value);
  };

  const onKeyDown = (e: KeyboardEvent): void => {
    if (e.key === "ArrowRight" || e.key === "ArrowDown") move(1);
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") move(-1);
    else return;
    e.preventDefault();
  };

  return (
    <div
      role="radiogroup"
      aria-label={props["aria-label"]}
      class={cx("flex items-center gap-1", props.class)}
      onKeyDown={onKeyDown}
    >
      <For each={props.options}>
        {(option) => {
          const active = () => option.value === props.value;
          const segment = (
            <button
              type="button"
              role="radio"
              aria-checked={active() ? "true" : "false"}
              tabindex={active() ? 0 : -1}
              onClick={() => props.onChange(option.value)}
              class={cx(
                // Every segment has a border and a pinned height, so picking reflows nothing (§4).
                "flex h-8 items-center justify-center gap-1.5 border px-3 text-label font-mono whitespace-nowrap",
                "outline-none focus-visible:shadow-focus",
                fills() && "min-w-0 flex-1",
                active()
                  ? "border-bright bg-bright text-bg font-medium"
                  : "border-transparent font-normal text-dim hover:bg-raised hover:text-text",
              )}
            >
              {option.icon ? <Icon name={option.icon} size={14} /> : null}
              {option.label}
            </button>
          );
          return option.description ? (
            <Tooltip
              delay={600}
              side="bottom"
              label={option.hint ?? option.description}
              class={cx(fills() && "min-w-0 flex-1")}
            >
              {segment}
            </Tooltip>
          ) : (
            segment
          );
        }}
      </For>
    </div>
  );
}
