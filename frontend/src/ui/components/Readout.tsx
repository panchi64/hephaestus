import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text, type TextTone } from "../primitives/Text";

export interface ReadoutProps {
  /** The hero value (tabular). */
  value: JSX.Element;
  /** Dim label beneath/above the value. */
  label?: string;
  /** Optional trailing unit, rendered dim and small next to the value. */
  unit?: string;
  /** `lg` = hero (one per screen). `md` = secondary readout. */
  size?: "md" | "lg";
  tone?: TextTone;
  /** Label position relative to the value. */
  labelPosition?: "top" | "bottom";
  class?: string;
}

/** The hero numeric value (§6.4). Tabular, bright, one `lg` per screen. */
export function Readout(props: ReadoutProps): JSX.Element {
  const valueVariant = () => (props.size === "md" ? "readout" : "readout-lg");
  const label = (
    <Show when={props.label}>
      <Text variant="label" tone="dim">
        {props.label}
      </Text>
    </Show>
  );
  return (
    <div class={cx("flex flex-col gap-1", props.class)}>
      <Show when={props.labelPosition !== "bottom"}>{label}</Show>
      <div class="flex items-baseline gap-1">
        <Text variant={valueVariant()} tone={props.tone ?? "bright"}>
          {props.value}
        </Text>
        {/* A unit is emitted by the process, not written by the interface, so
            it takes the mono voice (§2) beside the sans value. */}
        <Show when={props.unit}>
          <Text variant="meta" tone="dim">
            {props.unit}
          </Text>
        </Show>
      </div>
      <Show when={props.labelPosition === "bottom"}>{label}</Show>
    </div>
  );
}
