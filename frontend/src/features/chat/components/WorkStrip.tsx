import { Show } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { Icon, TickStrip, cx } from "~/ui";
import { workTicksLabel, type WorkTick } from "../workShape";
import { TraceButton, WorkCount } from "./WorkParts";

/** A turn's work as one row above its answer, where there is no margin to put it in. */
export function WorkStrip(props: {
  ticks: WorkTick[];
  /** False when the chat shows every step already. */
  opens: boolean;
  open: boolean;
  onToggle: () => void;
  onTrace?: () => void;
}): JSX.Element {
  return (
    <div class="mb-1 flex h-6 items-center gap-2">
      <Dynamic
        component={props.opens ? "button" : "div"}
        type={props.opens ? "button" : undefined}
        aria-expanded={
          props.opens ? (props.open ? "true" : "false") : undefined
        }
        aria-label={
          props.opens ? `Work, ${workTicksLabel(props.ticks)}` : undefined
        }
        onClick={() => {
          if (props.opens) props.onToggle();
        }}
        class={cx(
          "flex h-6 min-w-0 items-center gap-2 pr-1",
          props.opens && "hover:bg-raised",
        )}
      >
        <Show when={props.opens}>
          <Icon
            name={props.open ? "chevron-down" : "chevron-right"}
            size={12}
            class="shrink-0 text-dim"
          />
        </Show>
        <TickStrip
          ticks={props.ticks}
          aria-label={workTicksLabel(props.ticks)}
        />
        <WorkCount ticks={props.ticks} />
      </Dynamic>
      <TraceButton onTrace={props.onTrace} />
    </div>
  );
}
