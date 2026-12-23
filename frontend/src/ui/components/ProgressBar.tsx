import type { JSX } from "@solidjs/web";
import { pct } from "~/lib/format";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { DotGrid } from "./DotGrid";
import {
  PROGRESS_COLS,
  PROGRESS_ROWS,
  PROGRESS_TRACK,
  progressPath,
} from "./progressDots";

export interface ProgressBarProps {
  /** 0–100. */
  value: number;
  /** What is progressing. */
  "aria-label": string;
  class?: string;
}

/** How far work with a known end is, in braille dots that light one at a time, with the
 *  percentage beside them. It moves only when the value does. */
export function ProgressBar(props: ProgressBarProps): JSX.Element {
  const value = () => Math.max(0, Math.min(100, props.value));
  const whole = () => Math.floor(value());
  return (
    <div class={cx("flex items-center gap-3", props.class)}>
      <div
        role="progressbar"
        aria-label={props["aria-label"]}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={whole()}
        class="min-w-0 text-text"
      >
        <DotGrid
          cols={PROGRESS_COLS}
          rows={PROGRESS_ROWS}
          lit={progressPath(value())}
          rest={PROGRESS_TRACK}
          class="block h-auto max-w-full"
        />
      </div>
      <Text
        variant="micro"
        tone="bright"
        class="shrink-0 tabular-nums"
        aria-hidden="true"
      >
        {pct(whole())}
      </Text>
    </div>
  );
}
