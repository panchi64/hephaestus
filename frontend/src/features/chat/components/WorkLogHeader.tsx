import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text, TickStrip } from "~/ui";
import { workTicksLabel, type WorkTick } from "../workShape";
import { ProcessRow } from "./ProcessRow";

/** A 4px square (design §9), drawn in CSS so it centres on the midline in every font. */
function NodeSep(): JSX.Element {
  return <span aria-hidden="true" class="size-1 shrink-0 bg-mark" />;
}

/** Leads with the model's reason; `WorkLogLatest` beneath names the act. No throbber here:
 *  `TurnProgressRail` shows the live phase. */
export function WorkLogHeader(props: {
  /** The run's most recent reason, absent when nothing in it gave one. */
  summary?: string;
  /** Every step of the run, the rows that stay on screen included. */
  ticks: WorkTick[];
  open: boolean;
  /** False when every row is pinned, which drops the chevron. */
  foldable: boolean;
  onToggle: () => void;
  /** Open the turn's call trace in the stats dialog. */
  onTrace?: () => void;
}): JSX.Element {
  return (
    <ProcessRow
      open={props.open}
      foldable={props.foldable}
      onToggle={props.onToggle}
      label="Work log"
      /* The summary truncates, so the whole sentence is a hover away. */
      title={props.summary}
      /* From two steps up: a lone step is the row right below. */
      trailing={
        <>
          <Show when={props.ticks.length > 1}>
            <TickStrip
              ticks={props.ticks}
              aria-label={workTicksLabel(props.ticks)}
            />
          </Show>
          <Show when={props.onTrace}>
            {(open) => (
              <button
                type="button"
                aria-label="Open this turn's call trace"
                /* The row itself toggles the fold. */
                onClick={(e) => {
                  e.stopPropagation();
                  open()();
                }}
              >
                <Text variant="micro" tone="dim" class="hover:text-bright">
                  Trace
                </Text>
              </button>
            )}
          </Show>
        </>
      }
    >
      <Show when={props.summary}>
        {(summary) => (
          <>
            <NodeSep />
            {/* The only segment allowed to shrink (`ProcessRow`'s label rule). */}
            <Text variant="micro" tone="default" class="min-w-0 truncate">
              {summary()}
            </Text>
          </>
        )}
      </Show>
    </ProcessRow>
  );
}
