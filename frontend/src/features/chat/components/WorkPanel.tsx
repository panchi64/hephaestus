import { onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import { FloatingPanel, Text } from "~/ui";
import type { WorkTick } from "../workShape";
import { TraceButton, WorkCount } from "./WorkParts";
import { WorkTrail, type WorkTrailProps } from "./WorkTrail";

/** What the panel was opened from, and the stretch of steps to show first. */
export interface WorkPanelTarget {
  from: HTMLElement;
  stretch?: string;
}

/** The pane's title block covers what is higher than this. */
const CLEAR_TOP = 56;

/** A point beside the top of what opened it: a ribbon may be taller than the window. */
function beside(from: HTMLElement): DOMRect | null {
  if (!from.isConnected) return null;
  const { top, right } = from.getBoundingClientRect();
  return new DOMRect(
    right,
    Math.max(CLEAR_TOP, Math.min(top, window.innerHeight / 2)),
    0,
    0,
  );
}

/** A turn's work in full, over the transcript. */
export function WorkPanel(
  props: WorkTrailProps & {
    target: WorkPanelTarget | null;
    ticks: WorkTick[];
    onClose: () => void;
    onTrace?: () => void;
  },
): JSX.Element {
  // A live step's row goes when the step ends, and the panel still has to be kept on screen.
  let last: DOMRect | null = null;
  const anchor = (): DOMRect | null => {
    last = (props.target && beside(props.target.from)) ?? last;
    return last;
  };
  return (
    <FloatingPanel
      open={() => props.target !== null}
      onClose={() => props.onClose()}
      anchor={anchor}
      // The scroll padding is the sticky header's height.
      panelClass="scrollbar-thin max-h-[70vh] w-140 scroll-pt-8 overflow-y-auto"
      panel={() => {
        let body: HTMLDivElement | undefined;
        onSettled(() => {
          const id = props.target?.stretch;
          if (id === undefined) return;
          body
            ?.querySelector(`[data-stretch="${CSS.escape(id)}"]`)
            ?.scrollIntoView({ block: "start" });
        });
        return (
          <div ref={body}>
            <div class="sticky top-0 z-10 flex h-8 items-center gap-2 border-b border-line bg-surface px-3">
              <Text variant="micro" tone="bright">
                Work
              </Text>
              <WorkCount ticks={props.ticks} />
              <TraceButton
                onTrace={
                  props.onTrace &&
                  (() => {
                    props.onClose();
                    props.onTrace?.();
                  })
                }
              />
            </div>
            <div class="px-1 pb-2">
              <WorkTrail
                trail={props.trail}
                activeIds={props.activeIds}
                streaming={props.streaming}
                forceOpen={props.forceOpen}
                onResolveHostCommands={props.onResolveHostCommands}
                onOpenInView={props.onOpenInView}
                chipLookup={props.chipLookup}
                seenIndex={props.seenIndex}
              />
            </div>
          </div>
        );
      }}
    />
  );
}
