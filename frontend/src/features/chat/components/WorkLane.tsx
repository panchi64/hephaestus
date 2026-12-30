import { For, Match, Show, Switch, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, Text } from "~/ui";
import { useAgentName } from "../agentDirectory";
import type { BlockGroup, TrailEntry } from "../blocks";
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

/** The newest rows drawn while the turn runs, so a long one doesn't outgrow the view. */
const NEWEST = 8;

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
  trail: TrailEntry[];
  /** Every step of the turn. */
  ticks: WorkTick[];
  progress: Progress;
  /** Every row is drawn, rather than the newest. */
  open: boolean;
  onToggle: () => void;
  onOpenStretch: (stretch: string, from: HTMLElement) => void;
  onTrace?: () => void;
}): JSX.Element {
  const agentName = useAgentName();
  const rows = createMemo<Row[]>(() =>
    props.trail.flatMap((entry): Row[] => {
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
  const hidden = () =>
    props.open || !props.progress.live
      ? 0
      : Math.max(0, rows().length - NEWEST);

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
      <Show when={hidden() > 0}>
        <button
          type="button"
          onClick={() => props.onToggle()}
          class="flex h-5 items-center hover:bg-raised"
        >
          <Text variant="micro" tone="dim">
            +{hidden()} earlier
          </Text>
        </button>
      </Show>
      <For each={rows().slice(hidden())} keyed={({ id }) => id}>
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
                    onClick={(e) =>
                      props.onOpenStretch(it().id, e.currentTarget)
                    }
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
    </section>
  );
}
