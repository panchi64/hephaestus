import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text, type TextTone, type TextVariant } from "../primitives/Text";
import { met, parseInstant } from "~/lib/format";
import { useNow } from "~/lib/useNow";

export interface MetClockProps {
  /** ISO-8601 instant the thing started, from the backend. Absent, the clock reads
   *  `--:--:--`: "not started" must not render as zero. */
  startedAt?: string | null;
  /** Freeze at a fixed elapsed instead of ticking — for a run that has ended.
   *  ISO-8601; ignored without `startedAt`. */
  endedAt?: string | null;
  /** `meta` (default) beside other machine state, `plate` in a panel's
   *  band, where it sits next to an engraved legend. */
  variant?: Extract<TextVariant, "meta" | "plate" | "micro">;
  tone?: TextTone;
  /** Prefix the `T+`. On by default — it is what names the figure as elapsed
   *  rather than as a time of day. */
  prefix?: boolean;
  class?: string;
}

const PLACEHOLDER = "--:--:--";

/** Mission elapsed time (§10.16), `T+ 00:14:22`, from backend timestamps only: the
 *  frontend never decides when anything began. */
export function MetClock(props: MetClockProps): JSX.Element {
  // Subscribed unconditionally: behind a branch, a run ending would tear down and rebuild
  // the ref-counted ticker shared by every clock.
  const now = useNow();

  // `parseInstant`, never `Date.parse`: some backend timestamps carry no zone, which the
  // bare parse reads as local time, pinning a fresh clock at zero west of Greenwich.
  const started = (): number | null => {
    if (!props.startedAt) return null;
    const t = parseInstant(props.startedAt);
    return Number.isNaN(t) ? null : t;
  };

  const elapsed = (): string => {
    const from = started();
    if (from === null) return PLACEHOLDER;
    const ended = props.endedAt ? parseInstant(props.endedAt) : NaN;
    return met((Number.isNaN(ended) ? now() : ended) - from);
  };

  return (
    <Text
      variant={props.variant ?? "meta"}
      tone={props.tone ?? "dim"}
      class={cx("tabular-nums", props.class)}
    >
      {props.prefix === false ? elapsed() : `T+ ${elapsed()}`}
    </Text>
  );
}
