import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text, type TextTone } from "../primitives/Text";

export interface ProgressBarProps {
  /** 0–100. Omit for an indeterminate "Updating…" band (still no spinner). */
  value?: number;
  label?: string;
  /** Accent of the fill. Defaults to nominal. */
  tone?: Extract<TextTone, "nominal" | "warn" | "alert" | "info">;
  /** Show the numeric percentage (tabular) on the right. */
  showValue?: boolean;
  class?: string;
}

const fillBg: Record<NonNullable<ProgressBarProps["tone"]>, string> = {
  nominal: "bg-nominal",
  warn: "bg-warn",
  alert: "bg-alert",
  info: "bg-info",
};

/** Determinate progress as a mechanical bar — used for downloads, uploads,
 *  index passes. Never a spinner. */
export function ProgressBar(props: ProgressBarProps): JSX.Element {
  const clamped = () => Math.max(0, Math.min(100, props.value ?? 0));
  const determinate = () => props.value !== undefined;
  return (
    <div class={cx("flex flex-col gap-1", props.class)}>
      <Show when={props.label || props.showValue}>
        <div class="flex items-baseline justify-between gap-2">
          <Show when={props.label}>
            <Text variant="label" tone="dim">
              {props.label}
            </Text>
          </Show>
          <Show when={props.showValue && determinate()}>
            <Text variant="label" tone="bright">
              {clamped().toFixed(0)}%
            </Text>
          </Show>
        </div>
      </Show>
      <div
        class="h-1 w-full bg-raised"
        role="progressbar"
        aria-valuenow={determinate() ? clamped() : undefined}
      >
        <div
          class={cx(
            "h-full transition-[width]",
            fillBg[props.tone ?? "nominal"],
          )}
          style={{ width: determinate() ? `${clamped()}%` : "100%" }}
        />
      </div>
    </div>
  );
}
