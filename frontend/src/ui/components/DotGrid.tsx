import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { DOT, gridSpan } from "./dotPath";

export interface DotGridProps {
  cols: number;
  rows: number;
  /** The lit dots, as `dotsPath` draws them. */
  lit: string;
  /** Dots drawn dim behind them, for a track. */
  rest?: string;
  class?: string;
}

/** Braille dots on one even grid. Drawn, because a font sets characters further apart than
 *  the dots inside one. Takes the colour of the text around it; decorative, so the caller
 *  says in words what it shows. */
export function DotGrid(props: DotGridProps): JSX.Element {
  const width = () => gridSpan(props.cols);
  const height = () => gridSpan(props.rows);
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 ${width()} ${height()}`}
      width={width()}
      height={height()}
      fill="none"
      stroke-width={DOT}
      stroke-linecap="round"
      class={cx("shrink-0", props.class)}
    >
      <path d={props.rest ?? ""} class="stroke-line-strong" />
      <path d={props.lit} stroke="currentColor" />
    </svg>
  );
}
