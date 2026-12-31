import { For, Match, Show, Switch, createMemo, untrack } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, Text } from "~/ui";
import { useAgentName } from "../agentDirectory";
import { createArrivalTracker } from "../arrivals";
import type { BlockGroup, TrailEntry } from "../blocks";
import type { WorkUnit } from "../workFold";
import {
  latestReason,
  latestStep,
  liveSteps,
  workTicks,
  type Progress,
  type WorkStep,
  type WorkTick,
} from "../workShape";
import { TraceButton, WorkCount, WorkNote } from "./WorkParts";

type Row =
  | { kind: "note"; id: string; group: BlockGroup }
  | {
      kind: "stretch";
      id: string;
      ticks: WorkTick[];
      about?: string;
      /** False when the chat shows every step of it already. */
      opens: boolean;
    }
  | {
      kind: "live";
      id: string;
      stretch: string;
      step: WorkStep;
      opens: boolean;
    };

/** A turn's work written out in the margin: what the model said, how many steps each remark
 *  led to, and what is going on now. */
export function WorkLane(props: {
  units: WorkUnit[];
  /** Every step of the turn. */
  ticks: WorkTick[];
  progress: Progress;
  rowsRef: (el: HTMLElement) => void;
  unitRef: (id: string, el: HTMLElement) => void;
  onToggle: () => void;
  onOpenStretch: (stretch: string, from: HTMLElement) => void;
  onTrace?: () => void;
}): JSX.Element {
  // Seeded with what the lane opens on, and an id counts once: only a unit the running turn
  // just added fades in, never one written out again by hand.
  const arrivals = createArrivalTracker(
    untrack(() => props.units.map(({ id }) => id)),
  );
  const fresh = createMemo(() => arrivals(props.units.map(({ id }) => id)));

  return (
    <section aria-label="Work">
      <div class="flex h-6 items-center gap-2">
        <Show
          when={!props.progress.live}
          fallback={
            <Text variant="micro" tone="bright">
              Working
            </Text>
          }
        >
          <button
            type="button"
            aria-expanded="true"
            onClick={() => props.onToggle()}
            class="flex items-center gap-1 hover:bg-raised"
          >
            <Text variant="micro">Work</Text>
            <Icon name="chevron-right" size={12} class="text-dim" />
          </button>
        </Show>
        <WorkCount ticks={props.ticks} />
        <TraceButton onTrace={props.onTrace} />
      </div>
      <div ref={props.rowsRef}>
        <For each={props.units} keyed={({ id }) => id}>
          {(unit) => (
            <div
              ref={(el) => {
                const { id } = untrack(unit);
                props.unitRef(id, el);
                if (untrack(fresh).has(id)) el.classList.add("heph-fade-in");
              }}
            >
              <UnitRows
                entries={unit().entries}
                progress={props.progress}
                onOpenStretch={props.onOpenStretch}
              />
            </div>
          )}
        </For>
      </div>
    </section>
  );
}

function UnitRows(props: {
  entries: TrailEntry[];
  progress: Progress;
  onOpenStretch: (stretch: string, from: HTMLElement) => void;
}): JSX.Element {
  const agentName = useAgentName();
  const rows = createMemo<Row[]>(() =>
    props.entries.flatMap((entry): Row[] => {
      if (entry.kind === "note") return [entry];
      const settled = workTicks([entry.groups], props.progress).filter(
        (tick) => tick.state !== "live",
      );
      const step = latestStep(entry.groups);
      const opens = entry.rows.length > 0;
      const stretch: Row = {
        kind: "stretch",
        id: entry.id,
        opens,
        ticks: settled,
        about:
          latestReason(entry.groups) ?? agentName(step?.agent) ?? step?.detail,
      };
      return [
        ...(settled.length > 0 ? [stretch] : []),
        ...liveSteps(entry.groups, props.progress).map(
          ({ id, step: now }): Row => ({
            kind: "live",
            id: `live:${id}`,
            stretch: entry.id,
            step: now,
            opens,
          }),
        ),
      ];
    }),
  );
  return (
    <For each={rows()} keyed={({ id }) => id}>
      {(row) => {
        const note = () => {
          const it = row();
          return it.kind === "note" ? it : undefined;
        };
        const stretch = () => {
          const it = row();
          return it.kind === "stretch" ? it : undefined;
        };
        const live = () => {
          const it = row();
          return it.kind === "live" ? it : undefined;
        };
        return (
          <Switch>
            <Match when={note()}>
              {(it) => (
                <WorkNote
                  group={it().group}
                  class="block pt-0.5 pb-1.5 break-words whitespace-pre-line"
                />
              )}
            </Match>
            <Match when={stretch()}>
              {(it) => (
                <button
                  type="button"
                  disabled={!it().opens}
                  title={it().about}
                  onClick={(e) => props.onOpenStretch(it().id, e.currentTarget)}
                  class="flex h-5 w-full items-center gap-1.5 text-left enabled:hover:bg-raised"
                >
                  <Icon
                    name="chevron-right"
                    size={10}
                    class="shrink-0 text-dim"
                  />
                  <WorkCount ticks={it().ticks} />
                  <Text
                    variant="micro"
                    tone="dim"
                    class="ml-auto min-w-0 truncate"
                  >
                    {it().about}
                  </Text>
                </button>
              )}
            </Match>
            <Match when={live()}>
              {(it) => (
                <button
                  type="button"
                  disabled={!it().opens}
                  onClick={(e) =>
                    props.onOpenStretch(it().stretch, e.currentTarget)
                  }
                  class="flex h-5 w-full items-center gap-1.5 text-left enabled:hover:bg-raised"
                >
                  <span
                    aria-hidden="true"
                    class="heph-pulse size-1.5 shrink-0 bg-info"
                  />
                  <Text variant="micro" tone="info" class="min-w-0 truncate">
                    {[
                      it().step.label,
                      agentName(it().step.agent) ?? it().step.detail,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </Text>
                </button>
              )}
            </Match>
          </Switch>
        );
      }}
    </For>
  );
}
