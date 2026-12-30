import { createMemo, createSignal, onSettled } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { TickStrip, cx } from "~/ui";
import { fitTicks, workTicksLabel, type WorkTick } from "../workShape";

/** The space above the first mark, which sets it on the answer's first line. */
const TOP_PX = 8;

/** A turn's work as a column of marks in the margin, no taller than what it stands beside. */
export function WorkRibbon(props: {
  ticks: WorkTick[];
  /** False when the chat shows every step already. */
  opens: boolean;
  open: boolean;
  onOpen: (from: HTMLElement) => void;
}): JSX.Element {
  let box: HTMLElement | undefined;
  const [height, setHeight] = createSignal(Infinity);
  onSettled(() => {
    if (!box) return;
    const observer = new ResizeObserver(([entry]) =>
      setHeight(entry.borderBoxSize[0].blockSize),
    );
    observer.observe(box);
    return () => observer.disconnect();
  });
  const marks = createMemo(() => fitTicks(props.ticks, height() - TOP_PX));
  return (
    // The wrapper is measured: its control is rebuilt when there comes to be something to open.
    <div
      ref={(el) => {
        box = el;
      }}
      class="h-full"
    >
      <Dynamic
        component={props.opens ? "button" : "div"}
        type={props.opens ? "button" : undefined}
        aria-expanded={
          props.opens ? (props.open ? "true" : "false") : undefined
        }
        aria-label={
          props.opens ? `Work, ${workTicksLabel(props.ticks)}` : undefined
        }
        onClick={(e: MouseEvent & { currentTarget: HTMLElement }) => {
          if (props.opens) props.onOpen(e.currentTarget);
        }}
        class={cx(
          "flex h-full items-start overflow-hidden border-r border-line-strong pr-3 pl-1",
          props.opens && "hover:bg-raised",
        )}
        style={{ "padding-top": `${TOP_PX}px` }}
      >
        <TickStrip
          vertical
          ticks={marks()}
          aria-label={workTicksLabel(props.ticks)}
        />
      </Dynamic>
    </div>
  );
}
