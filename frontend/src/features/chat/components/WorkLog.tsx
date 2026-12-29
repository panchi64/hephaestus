import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, cx } from "~/ui";
import { createArrivalTracker } from "../arrivals";
import type { WorkLogEntry } from "../blocks";
import { latestReason, workShape, workTicks } from "../workShape";
import {
  BlockRow,
  fullWidthTop,
  type RowHandlers,
  type TopSpacing,
} from "./BlockRow";
import { type BranchEdge } from "./Branch";
import { SchematicContext } from "./ProcessRow";
import { WorkLogHeader } from "./WorkLogHeader";
import { WorkLogLatest } from "./WorkLogLatest";

/** One log per turn. Pinned rows (`pinsRunInline` in `blocks.ts`) stay visible where they
 *  happened, so the fold closes around them instead of being one `Collapse`. */
export function WorkLog(
  props: {
    entries: WorkLogEntry[];
    /** Owned by the turn: a streaming delta remounts the log and would reset a local signal. */
    open: boolean;
    onToggle: () => void;
    forceOpen?: boolean;
    top?: TopSpacing;
    /** Groups with a call in flight, for the trunk's light. */
    activeIds?: ReadonlySet<string>;
    streaming?: boolean;
    onTrace?: () => void;
  } & RowHandlers,
): JSX.Element {
  /* The reason and the marks read the whole run, a pinned live call included. The latest
     step reads the fold only: a pinned row is on screen already, and would show twice. */
  const groups = createMemo(() => props.entries.map((e) => e.group));
  const summary = createMemo(() => latestReason(groups()));
  const ticks = createMemo(() => workTicks(groups(), props.streaming === true));
  const folded = createMemo(() =>
    workShape(props.entries.filter((e) => !e.pinned).map((e) => e.group)),
  );
  /* Every row is on screen already, so the chevron would open onto nothing. */
  const foldable = createMemo(() => folded().steps > 0);
  /** Whether the foldable segments are showing. `forceOpen` is the turn's expand-all. */
  const open = () => props.open || props.forceOpen === true;

  /* A stretch of foldable rows shares one `Collapse`, not one per row. Keyed by string: each
     recompute mints fresh entries, and reference keys would remount every row. */
  const segments = createMemo(() => {
    const out: { key: string; pinned: boolean; ids: string[] }[] = [];
    for (const entry of props.entries) {
      const tail = out[out.length - 1];
      const id = entry.group.id;
      if (tail && tail.pinned === entry.pinned) tail.ids.push(id);
      else
        out.push({
          key: `${entry.pinned ? "p" : "f"}:${id}`,
          pinned: entry.pinned,
          ids: [id],
        });
    }
    return out;
  });
  const segmentKeys = createMemo(() => segments().map((s) => s.key));
  const segmentByKey = createMemo(
    () => new Map(segments().map((s) => [s.key, s] as const)),
  );
  const entryById = createMemo(
    () => new Map(props.entries.map((e) => [e.group.id, e] as const)),
  );

  /* A row traces in only if it mounts as newly added during a stream, so rows that move,
     a log being opened and a thread loading from history all stay still. */
  let arrivals: ReturnType<typeof createArrivalTracker> | undefined;
  const fresh = createMemo(() => {
    const ids = props.entries.map((e) => e.group.id);
    arrivals ??= createArrivalTracker(ids);
    return arrivals(ids);
  });
  // Latched on the first read: an arrival is the row's mount, not a state it keeps.
  const arrives = (id: string) =>
    createMemo<boolean | undefined>(
      (latched) => latched ?? (props.streaming === true && fresh().has(id)),
    );

  /* Rows hanging off the trunk, in drawn order: the last one ends it with an elbow. */
  const drawn = createMemo(() => {
    const ids: string[] = [];
    const latestId = folded().latestId;
    if (!open() && latestId) ids.push(latestId);
    for (const e of props.entries) if (open() || e.pinned) ids.push(e.group.id);
    return ids;
  });
  const edgeOf = (id: string): BranchEdge => {
    const ids = drawn();
    return { first: ids[0] === id, last: ids[ids.length - 1] === id };
  };

  return (
    <div class={cx("relative", fullWidthTop(props.top))}>
      {/* The trunk from the header chevron's foot (18px) to the row's (24px). Drawn here
          because the first branch may sit inside a `Collapse`, which clips. */}
      <Show when={drawn().length > 0}>
        <span
          aria-hidden="true"
          class="pointer-events-none absolute top-4.5 left-3.5 h-1.5 w-px bg-line"
        />
      </Show>
      <WorkLogHeader
        summary={summary()}
        ticks={ticks()}
        open={props.open}
        foldable={foldable()}
        onToggle={() => props.onToggle()}
        onTrace={props.onTrace}
      />
      {/* The step is read through the inner `Show`: a keyed child runs untracked, and a
          block can change in place under one id. */}
      <SchematicContext value={true}>
        <Show when={!open() && folded().latestId} keyed>
          {(id: string) => {
            const trace = arrives(id);
            return (
              <Show when={folded().latest}>
                {(step) => (
                  <WorkLogLatest
                    step={step()}
                    edge={edgeOf(id)}
                    trace={trace()}
                  />
                )}
              </Show>
            );
          }}
        </Show>
        <For each={segmentKeys()}>
          {(key) => {
            const ids = () => segmentByKey().get(key)?.ids ?? [];
            const list = () => (
              <For each={ids()}>
                {(id) => {
                  const trace = arrives(id);
                  return (
                    <Show when={entryById().get(id)}>
                      {(entry) => (
                        <BlockRow
                          group={entry().group}
                          active={props.activeIds?.has(id)}
                          streaming={props.streaming}
                          trace={trace()}
                          edge={edgeOf(id)}
                          forceOpen={props.forceOpen}
                          onResolveHostCommands={props.onResolveHostCommands}
                          onOpenInView={props.onOpenInView}
                          chipLookup={props.chipLookup}
                          seenIndex={props.seenIndex}
                        />
                      )}
                    </Show>
                  );
                }}
              </For>
            );
            /* The key carries the kind, so a segment never changes kind in place. */
            if (key.startsWith("p:")) return list();
            // Built on the first open, then kept, so a row stays as it was left when the
            // log is shut and opened again.
            const opened = createMemo<boolean>((was) => was === true || open());
            const rows = createMemo(() => (opened() ? list() : undefined));
            return <Collapse open={open()}>{rows()}</Collapse>;
          }}
        </For>
      </SchematicContext>
    </div>
  );
}
