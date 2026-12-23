import { createEffect, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useMediaQuery } from "~/lib/useMediaQuery";
import { DotGrid } from "./DotGrid";
import {
  PATTERN_COLS,
  PATTERN_PATHS,
  PATTERN_ROWS,
  PATTERNS,
  type WorkKind,
} from "./dotPatterns";

export interface WorkPatternProps {
  kind: WorkKind;
  class?: string;
}

/** What is being done right now, as a small moving picture in hard cuts (§8). It carries no
 *  words, so a label always sits beside it. Where there is room for one character only, use
 *  `Frames`: at that size the pictures look alike. */
export function WorkPattern(props: WorkPatternProps): JSX.Element {
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const [now, setNow] = createSignal(performance.now());

  createEffect(
    () => (reduced() ? null : PATTERNS[props.kind].stepMs),
    (stepMs) => {
      if (stepMs === null) return;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const tick = (): void => {
        clearTimeout(timer);
        if (document.hidden) return;
        const at = performance.now();
        setNow(at);
        timer = setTimeout(tick, stepMs - (at % stepMs));
      };
      tick();
      document.addEventListener("visibilitychange", tick);
      return () => {
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", tick);
      };
    },
  );

  // Read off the page's clock, so a remount or a second copy never falls out of step.
  const path = (): string => {
    const { stepMs, still } = PATTERNS[props.kind];
    const paths = PATTERN_PATHS[props.kind];
    return paths[reduced() ? still : Math.floor(now() / stepMs) % paths.length];
  };

  return (
    <DotGrid
      cols={PATTERN_COLS}
      rows={PATTERN_ROWS}
      lit={path()}
      class={props.class}
    />
  );
}
