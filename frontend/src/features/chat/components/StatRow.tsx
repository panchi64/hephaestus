import { children, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text } from "~/ui";

/** A figure or setting in the stats panel. The explanation is printed, not left to a hover. */
export function StatRow(props: {
  label: string;
  /** Absent for a row whose body is its control (`children`) rather than a figure. */
  value?: JSX.Element;
  hint: string;
  children?: JSX.Element;
}): JSX.Element {
  // Resolved once each: a JSX prop read twice — once to test it, once to render it —
  // would build its elements twice.
  const value = children(() => props.value);
  const control = children(() => props.children);
  return (
    <div class="flex flex-col gap-0.5">
      <div class="flex items-baseline justify-between gap-3">
        <Text variant="label" tone="dim" class="shrink-0">
          {props.label}
        </Text>
        <Show when={value()}>
          <Text
            variant="micro"
            tone="bright"
            class="min-w-0 text-right tabular-nums"
          >
            {value()}
          </Text>
        </Show>
      </div>
      <Text variant="caption" tone="dim">
        {props.hint}
      </Text>
      <Show when={control()}>
        <div class="pt-1">{control()}</div>
      </Show>
    </div>
  );
}
