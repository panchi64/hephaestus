import { createMemo, createSignal, onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import { TickStrip } from "~/ui";
import { fitTicks, workTicksLabel, type WorkTick } from "../workShape";

/** The space above the first mark, which sets it on the answer's first line. */
const TOP_PX = 8;

/** A turn's work as a column of marks in the margin, no taller than what it stands beside. */
export function WorkRibbon(props: {
  ticks: WorkTick[];
  open: boolean;
  onOpen: (from: HTMLElement) => void;
}): JSX.Element {
  let button: HTMLButtonElement | undefined;
  const [height, setHeight] = createSignal(Infinity);
  onSettled(() => {
    if (!button) return;
    const observer = new ResizeObserver(([entry]) =>
      setHeight(entry.borderBoxSize[0].blockSize),
    );
    observer.observe(button);
    return () => observer.disconnect();
  });
  const marks = createMemo(() => fitTicks(props.ticks, height() - TOP_PX));
  return (
    <button
      ref={button}
      type="button"
      aria-expanded={props.open ? "true" : "false"}
      aria-label={`Work, ${workTicksLabel(props.ticks)}`}
      onClick={(e) => props.onOpen(e.currentTarget)}
      class="flex h-full items-start overflow-hidden border-r border-line-strong pr-3 pl-1 hover:bg-raised"
      style={{ "padding-top": `${TOP_PX}px` }}
    >
      <TickStrip
        vertical
        ticks={marks()}
        aria-label={workTicksLabel(props.ticks)}
      />
    </button>
  );
}
