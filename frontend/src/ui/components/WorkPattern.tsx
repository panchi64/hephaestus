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

/** The work being done, as a small moving picture (§8); a label always sits beside it.
 *  With room for one character only, use `Frames`, as the pictures look alike that small. */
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
