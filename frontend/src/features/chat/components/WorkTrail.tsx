import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createArrivalTracker } from "../arrivals";
import type { BlockGroup, TrailEntry } from "../blocks";
import { BlockRow, type RowHandlers } from "./BlockRow";
import type { BranchEdge } from "./Branch";
import { SchematicContext } from "./ProcessRow";
import { WorkNote } from "./WorkParts";

export interface WorkTrailProps extends RowHandlers {
  trail: TrailEntry[];
  /** Groups with something going on in them, for the trunk's light. */
  activeIds: ReadonlySet<string>;
  streaming?: boolean;
  forceOpen?: boolean;
}

interface Row {
  group: BlockGroup;
  /** Set on a stretch's first row, for a link to land on. */
  stretch?: string;
}

/** A turn's work in full: every step as its own card on one trunk, with what the model said
 *  between them. */
export function WorkTrail(props: WorkTrailProps): JSX.Element {
  const rows = createMemo<Row[]>(() =>
    props.trail.flatMap((entry): Row[] =>
      entry.kind === "note"
        ? [{ group: entry.group }]
        : entry.rows.map((group, i) => ({
            group,
            stretch: i === 0 ? entry.id : undefined,
          })),
    ),
  );
  const edgeOf = (id: string): BranchEdge => ({
    first: rows()[0]?.group.id === id,
    last: rows().at(-1)?.group.id === id,
  });

  /* A row traces in only if it mounts as newly added during a stream, so a log being opened
     and a thread loading from history stay still. */
  let arrivals: ReturnType<typeof createArrivalTracker> | undefined;
  const fresh = createMemo(() => {
    const ids = rows().map(({ group }) => group.id);
    arrivals ??= createArrivalTracker(ids);
    return arrivals(ids);
  });

  return (
    <SchematicContext value={true}>
      <For each={rows()} keyed={({ group }) => group.id}>
        {(row) => {
          // Latched on the first read: an arrival is the row's mount, not a state it keeps.
          const trace = createMemo<boolean | undefined>(
            (latched) =>
              latched ??
              (props.streaming === true && fresh().has(row().group.id)),
          );
          return (
            <div data-stretch={row().stretch}>
              <Show
                when={row().group.kind === "text"}
                fallback={
                  <BlockRow
                    group={row().group}
                    active={props.activeIds.has(row().group.id)}
                    streaming={props.streaming}
                    trace={trace()}
                    edge={edgeOf(row().group.id)}
                    forceOpen={props.forceOpen}
                    onResolveHostCommands={props.onResolveHostCommands}
                    onOpenInView={props.onOpenInView}
                    chipLookup={props.chipLookup}
                    seenIndex={props.seenIndex}
                  />
                }
              >
                <div class="relative py-1.5 pr-1.5 pl-7">
                  <span
                    aria-hidden="true"
                    class="pointer-events-none absolute inset-y-0 left-3.5 border-l border-line"
                  />
                  <WorkNote
                    group={row().group}
                    class="block break-words whitespace-pre-line"
                  />
                </div>
              </Show>
            </div>
          );
        }}
      </For>
    </SchematicContext>
  );
}
