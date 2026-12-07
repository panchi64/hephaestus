import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";

export interface CheckboxProps {
  checked?: boolean;
  onChange?: (checked: boolean) => void;
  label?: string;
  disabled?: boolean;
  class?: string;
}

/** Square checkbox with a registry check glyph. Native input drives a11y. */
export function Checkbox(props: CheckboxProps): JSX.Element {
  return (
    <label
      class={cx(
        "inline-flex items-center gap-2",
        props.disabled ? "cursor-not-allowed opacity-40" : "cursor-pointer",
        props.class,
      )}
    >
      <input
        type="checkbox"
        class="sr-only"
        checked={props.checked}
        disabled={props.disabled}
        onChange={(e) => props.onChange?.(e.currentTarget.checked)}
      />
      <span
        class={cx(
          "flex size-4 items-center justify-center border transition-colors",
          props.checked
            ? "border-bright text-bright"
            : "border-line text-transparent",
        )}
        aria-hidden="true"
      >
        <Show when={props.checked}>
          <Icon name="check" size={12} />
        </Show>
      </span>
      <Show when={props.label}>
        <Text variant="label" tone="default">
          {props.label}
        </Text>
      </Show>
    </label>
  );
}
