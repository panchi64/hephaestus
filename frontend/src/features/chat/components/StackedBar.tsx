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

/** A hairline bar split into runs, drawn against a fixed track.
 *
 *  Shared by the context gauge's fullness bar and the compaction divider's before/after
 *  pair, which are the same picture asked two questions: what is this bar's full width,
 *  and how much of it is spent. Having one of them is what keeps the two reading as the
 *  same instrument rather than as two charts that happen to be near each other.
 *
 *  **What it deliberately does not own** is the denominator. A caller passes shares, so
 *  the decision of what 100% *means* — the model's window in one case, the larger of the
 *  two token figures in the other — stays with the surface that can explain it. A bar
 *  that normalised its own input would quietly answer a different question in each place.
 *
 *  Colour is never a category here: the fills are luminance steps, because in this
 *  codebase hue means severity and nothing else. */
export function StackedBar(props: {
  segments: BarSegment[];
  /** Tailwind height utility. The gauge's bar is `h-1`; callers wanting a heavier
   *  reading pass their own rather than scaling this one with a variant. */
  height?: string;
}): JSX.Element {
  return (
    <div
      // Square. The control radius is sized for a 32px control, and on a 4px
      // gauge a 3px corner eats the whole height — the ends round off into
      // lozenges and the first and last segment lose the colour that is the
      // reading. This is an instrument band, and §7 keeps those at `radius-0`.
      class={["flex w-full overflow-hidden bg-line", props.height ?? "h-1"]}
    >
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
