import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { StatusDot, statusTone, type Status } from "./StatusDot";

export type { Status };

export interface StatusFlagProps {
  /** Lights the lamp in its accent. Idle, the default, has no lamp. */
  status?: Status;
  /** Pulse the lamp to signal live activity (e.g. a stream in flight). */
  pulse?: boolean;
  class?: string;
  /** Sentence case; the style sets it in capitals. */
  children: string;
}

/** The state of a flag that counts what is working: at rest while nothing is. */
export const countStatus = (working: number): Status =>
  working > 0 ? "nominal" : "idle";

/** A machine state (§10.5): a square lamp and a word. The lamp carries the hue and the
 *  word stays dim, except in `warn` and `alert`, which are meant to interrupt. */
export function StatusFlag(props: StatusFlagProps): JSX.Element {
  const status = () => props.status ?? "idle";
  const tone = () => {
    const s = status();
    return s === "warn" || s === "alert" ? statusTone[s] : "dim";
  };
  return (
    <span class={cx("inline-flex items-center gap-1.5 py-0.5", props.class)}>
      {status() !== "idle" && (
        <StatusDot status={status()} pulse={props.pulse} />
      )}
      <Text variant="meta" tone={tone()}>
        {props.children}
      </Text>
    </span>
  );
}
