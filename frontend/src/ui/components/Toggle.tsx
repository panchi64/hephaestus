import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";

export interface ToggleProps {
  checked?: boolean;
  onChange?: (checked: boolean) => void;
  label?: string;
  /** Names the switch where the text beside it isn't its `label`. */
  "aria-label"?: string;
  disabled?: boolean;
  class?: string;
}

/** Mechanical two-state switch: a square thumb snaps across a hairline track.
 *  No sliding flourish — the thumb position is instant. */
export function Toggle(props: ToggleProps): JSX.Element {
  return (
    <label
      class={cx(
        "inline-flex items-center gap-2",
        props.disabled ? "cursor-not-allowed opacity-40" : "cursor-pointer",
        props.class,
      )}
    >
      <button
        type="button"
        role="switch"
        aria-label={props["aria-label"]}
        aria-checked={props.checked ? "true" : "false"}
        disabled={props.disabled}
        onClick={() => props.onChange?.(!props.checked)}
        class={cx(
          "relative h-4 w-7 border transition-colors",
          props.checked ? "border-bright bg-raised" : "border-line bg-surface",
        )}
      >
        <span
          class={cx(
            "absolute top-0.5 size-2.5 transition-[left]",
            props.checked ? "left-[14px] bg-bright" : "left-0.5 bg-mark",
          )}
          aria-hidden="true"
        />
      </button>
      <Show when={props.label}>
        <Text variant="label" tone="default">
          {props.label}
        </Text>
      </Show>
    </label>
  );
}
