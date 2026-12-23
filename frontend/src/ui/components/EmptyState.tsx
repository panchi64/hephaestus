import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon, type IconProps } from "../primitives/Icon";

export interface EmptyStateProps {
  /** Primary line. Defaults to "No data". */
  message?: string;
  /** Secondary dim hint. */
  hint?: string;
  icon?: IconProps["name"];
  /** Optional action (e.g. a Button). */
  action?: JSX.Element;
  class?: string;
}

/** "No data" placeholder for empty regions (§10 states). */
export function EmptyState(props: EmptyStateProps): JSX.Element {
  return (
    <div
      data-read="empty"
      class={cx(
        "flex flex-col items-center justify-center gap-2 px-4 py-8 text-center",
        props.class,
      )}
    >
      <Show when={props.icon}>
        <Icon name={props.icon!} size={24} class="text-mark" />
      </Show>
      <Text variant="label" tone="dim">
        {props.message ?? "No data"}
      </Text>
      <Show when={props.hint}>
        <Text variant="caption" tone="dim">
          {props.hint}
        </Text>
      </Show>
      <Show when={props.action}>
        <div class="mt-2">{props.action}</div>
      </Show>
    </div>
  );
}
