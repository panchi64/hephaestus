import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { type TextTone } from "../primitives/Text";

/** Semantic status. Each maps to exactly one accent (§4 color discipline). */
export type Status =
  "idle" | "live" | "nominal" | "warn" | "alert" | "info" | "queue";

/** The one Status → accent mapping; every status indicator reads it, so a state's colour
 *  never differs between surfaces. */
export const statusTone: Record<Status, TextTone> = {
  idle: "dim",
  live: "nominal",
  nominal: "nominal",
  warn: "warn",
  alert: "alert",
  info: "info",
  queue: "queue",
};

export interface StatusDotProps {
  /** Drives the accent. Defaults to idle (neutral, at rest). */
  status?: Status;
  /** Hard-stepped pulse to signal live activity (cursor-blink family, §8). */
  pulse?: boolean;
  /** `dot` (default) is a 6px mark beside a label; `square` is 8px, for a mark that has
   *  to read on its own (§2). */
  shape?: "dot" | "square";
  /** Accessible name. Omit for a mark that merely restates adjacent text (the
   *  default: `aria-hidden`, since §4 already requires a label beside it). */
  label?: string;
  class?: string;
}

/** The shared state mark, coloured by `bg-current` over the tone's text colour. */
export function StatusDot(props: StatusDotProps): JSX.Element {
  return (
    <span
      class={cx(
        "inline-block shrink-0 bg-current",
        props.shape === "square" ? "size-2" : "size-1.5",
        `text-${statusTone[props.status ?? "idle"]}`,
        props.pulse && "heph-pulse",
        props.class,
      )}
      aria-label={props.label}
      aria-hidden={props.label ? undefined : "true"}
    />
  );
}
