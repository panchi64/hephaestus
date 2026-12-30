import type { JSX } from "@solidjs/web";
import { Icon, TickStrip } from "~/ui";
import { workTicksLabel, type WorkTick } from "../workShape";
import { TraceButton, WorkCount } from "./WorkParts";

/** A turn's work as one row above its answer, where there is no margin to put it in. */
export function WorkStrip(props: {
  ticks: WorkTick[];
  open: boolean;
  onToggle: () => void;
  onTrace?: () => void;
}): JSX.Element {
  return (
    <div class="mb-1 flex h-6 items-center gap-2">
      <button
        type="button"
        aria-expanded={props.open ? "true" : "false"}
        aria-label={`Work, ${workTicksLabel(props.ticks)}`}
        onClick={() => props.onToggle()}
        class="flex h-6 min-w-0 items-center gap-2 pr-1 hover:bg-raised"
      >
        <Icon
          name={props.open ? "chevron-down" : "chevron-right"}
          size={12}
          class="shrink-0 text-dim"
        />
        <TickStrip
          ticks={props.ticks}
          aria-label={workTicksLabel(props.ticks)}
        />
        <WorkCount ticks={props.ticks} />
      </button>
      <TraceButton onTrace={props.onTrace} />
    </div>
  );
}
