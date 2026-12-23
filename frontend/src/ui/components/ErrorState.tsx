import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";
import { Button } from "./Button";

export interface ErrorStateProps {
  /** Primary line. Defaults to "Something went wrong". */
  message?: string;
  /** Secondary detail — surface the actual error reason here. */
  hint?: string;
  /** Shows a RETRY button when provided. */
  onRetry?: () => void;
  retryLabel?: string;
  class?: string;
}

/** Alert-toned failure placeholder with an optional retry — the error sibling
 *  to LoadingText / EmptyState (§6 states). Use for failed resources/actions. */
export function ErrorState(props: ErrorStateProps): JSX.Element {
  return (
    <div
      data-read="error"
      class={cx(
        "flex flex-col items-center justify-center gap-2 px-4 py-8 text-center",
        props.class,
      )}
    >
      <Icon name="warning" size={24} class="text-alert" />
      <Text variant="label" tone="alert">
        {props.message ?? "Something went wrong"}
      </Text>
      <Show when={props.hint}>
        <Text variant="caption" tone="dim">
          {props.hint}
        </Text>
      </Show>
      <Show when={props.onRetry}>
        <Button
          variant="default"
          size="sm"
          leading="refresh"
          class="mt-2"
          onClick={() => props.onRetry!()}
        >
          {props.retryLabel ?? "Retry"}
        </Button>
      </Show>
    </div>
  );
}
