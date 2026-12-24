import { For } from "solid-js";
import type { JSX } from "@solidjs/web";

/** One run of a stacked bar: how wide, and which neutral step it is drawn in. */
export interface BarSegment {
  key: string;
  /** Share of the bar's full width, 0–100. */
  share: number;
  /** A background utility (`bg-mark` / `bg-text` / `bg-bright` / `bg-line`). */
  fill: string;
}

/** Callers pass shares, so what 100% means stays theirs. Fills are luminance steps, never
 *  hues: hue means severity here. */
export function StackedBar(props: {
  segments: BarSegment[];
  /** Tailwind height utility; defaults to `h-1`. */
  height?: string;
}): JSX.Element {
  return (
    <div class={["flex w-full overflow-hidden bg-line", props.height ?? "h-1"]}>
      <For each={props.segments}>
        {(segment) => (
          <div
            class={`h-full ${segment.fill}`}
            style={{ width: `${segment.share}%` }}
          />
        )}
      </For>
    </div>
  );
}
