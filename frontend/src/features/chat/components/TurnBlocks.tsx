import { For, Show, createMemo, createSignal, untrack } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Reveal } from "~/ui";
import type { AssistantBlock } from "../model";
import { groupBlocks, liveToolGroupIds, splitTurn } from "../blocks";
import type { ViewItem } from "../viewport/viewItems";
import { LANE_PX, MARGIN_GAP_PX, useWorkPlacement } from "../workPlacement";
import { workTicks, type Progress } from "../workShape";
import { BlockRow, type ChipLookupEntry, type RowHandlers } from "./BlockRow";
import { SchematicContext } from "./ProcessRow";
import { WorkLane } from "./WorkLane";
import { WorkPanel, type WorkPanelTarget } from "./WorkPanel";
import { WorkRibbon } from "./WorkRibbon";
import { WorkStrip } from "./WorkStrip";
import { WorkTrail } from "./WorkTrail";

/** An assistant turn: what it says and needs in the chat, and its work beside that, in the
 *  margin where there is one. */
export function TurnBlocks(
  props: {
    blocks: AssistantBlock[] | undefined;
    streaming?: boolean;
    /** Expand-all / collapse-all from the turn header. */
    forceOpen?: boolean;
    /** The conversation's consolidated View list, for the inline chips' own
     *  version/time/NEW metadata — see `RowHandlers.chipLookup`. */
    viewItems?: () => ViewItem[];
    /** The "seen through" pointer — see `RowHandlers.seenIndex`. */
    seenKey?: () => string | null;
    /** Open this turn's call trace; absent where there is no trace view (a sub-agent's
     *  transcript). */
    onTrace?: () => void;
  } & Omit<RowHandlers, "chipLookup" | "seenIndex">,
): JSX.Element {
  const placement = useWorkPlacement();
  const groups = createMemo(() => groupBlocks(props.blocks));
  const split = createMemo(() =>
    splitTurn(groups(), { streaming: props.streaming }),
  );
  const progress = createMemo<Progress>(() => {
    const tail = groups().at(-1);
    return {
      live: props.streaming === true,
      thinkingId:
        props.streaming && tail?.kind === "thinking" ? tail.id : undefined,
    };
  });
  const ticks = createMemo(() =>
    workTicks(
      split().trail.flatMap((entry) =>
        entry.kind === "steps" ? [entry.groups] : [],
      ),
      progress(),
    ),
  );

  // One key -> {item, index} lookup for the turn's inline chips, built once per
  // View-list change (not per chip) — mirrors `ViewTimelineRail`'s own use of
  // `classifyViewItem`/`viewItemVersionLabel`/`viewItemTimeLabel` for the same
  // data. `seenIndex` is the "seen through" key's position in that same
  // chronological list (-1 when unset or no longer present, e.g. a rewind).
  const chipLookup = createMemo(() => {
    const items = props.viewItems?.() ?? [];
    const map = new Map<string, ChipLookupEntry>();
    items.forEach((item, index) => map.set(item.key, { item, index }));
    return map;
  });
  const seenIndex = createMemo(() => {
    const items = props.viewItems?.() ?? [];
    const key = props.seenKey?.() ?? null;
    return key ? items.findIndex((i) => i.key === key) : -1;
  });
  // While streaming, the trailing group is live by position and any group with a call
  // in flight is live by state. Parallel calls make those different groups, so naming
  // only the tail would un-light the rest of a batch that is still running.
  const activeIds = createMemo(() => {
    const gs = groups();
    if (!props.streaming || !gs.length) return new Set<string>();
    const ids = liveToolGroupIds(gs);
    ids.add(gs[gs.length - 1].id);
    return ids;
  });

  // Held here, so it outlives what shows it as the turn ends or the pane is resized.
  const [open, setOpen] = createSignal(false);
  const toggle = (): void => {
    setOpen((v) => !v);
  };
  const [panel, setPanel] = createSignal<WorkPanelTarget | null>(null);
  const [expanded, setExpanded] = createSignal(false);
  const hasWork = () => ticks().length > 0;
  const inLane = () =>
    hasWork() && placement() === "lane" && (props.streaming || open());
  const inRibbon = () => hasWork() && placement() !== "strip" && !inLane();
  const inStrip = () => hasWork() && placement() === "strip";
  const written = () =>
    hasWork() && (props.forceOpen ?? (inStrip() && expanded()));

  /* Whether a row should materialize as it arrives.

     Latched at mount, so it never changes. A live turn's blocks appear one at a
     time, and each one popping into place would jolt the reply. A turn read from
     history mounts all of its rows at once, and animating those would be a whole
     transcript moving on load, which §8 forbids. Following `streaming`, the
     wrapper element would change when the run ended and flash the entire turn. */
  const revealRows = createMemo<boolean | undefined>(
    (latched) => latched ?? Boolean(props.streaming),
  );

  return (
    <div>
      <Show when={inStrip()}>
        <WorkStrip
          ticks={ticks()}
          open={written()}
          onToggle={() => {
            setExpanded((v) => !v);
          }}
          onTrace={props.onTrace}
        />
      </Show>
      <Collapse open={written()}>
        <div class="pb-2">
          <WorkTrail
            trail={split().trail}
            activeIds={activeIds()}
            streaming={props.streaming}
            forceOpen={props.forceOpen}
            onResolveHostCommands={props.onResolveHostCommands}
            onOpenInView={props.onOpenInView}
            chipLookup={chipLookup()}
            seenIndex={seenIndex()}
          />
        </div>
      </Collapse>
      {/* The margin is drawn left of the turn's own box, so the text beside it has one place
          and one width whatever stands there. The lane is in the flow: it may be the taller
          of the two, and the next turn has to clear it. */}
      <div class="relative flex min-h-6">
        <Show when={inLane()}>
          <div
            class="shrink-0 border-r border-line-strong pr-4"
            style={{
              width: `${LANE_PX}px`,
              "margin-left": `${-(LANE_PX + MARGIN_GAP_PX)}px`,
              "margin-right": `${MARGIN_GAP_PX}px`,
            }}
          >
            <WorkLane
              trail={split().trail}
              ticks={ticks()}
              progress={progress()}
              open={open()}
              onToggle={toggle}
              onOpenStretch={(stretch, from) => setPanel({ from, stretch })}
              onTrace={props.onTrace}
            />
          </div>
        </Show>
        <Show when={inRibbon()}>
          <div
            class="absolute inset-y-0 right-full"
            style={{ "margin-right": `${MARGIN_GAP_PX}px` }}
          >
            <WorkRibbon
              ticks={ticks()}
              open={panel() !== null}
              onOpen={(from) => {
                if (placement() === "lane") setOpen(true);
                else setPanel({ from });
              }}
            />
          </div>
        </Show>
        <div class="min-w-0 flex-1">
          <For each={split().main} keyed={({ id }) => id}>
            {(group, index) => {
              // Read once: a group keeps its kind for as long as it keeps its id.
              const isWork = untrack(() =>
                ["tool", "host_command"].includes(group().kind),
              );
              const row = (
                <SchematicContext value={isWork}>
                  <BlockRow
                    group={group()}
                    active={activeIds().has(group().id)}
                    pending={split().pendingId === group().id}
                    streaming={props.streaming}
                    top={index() === 0 ? "none" : "gap"}
                    forceOpen={props.forceOpen}
                    onResolveHostCommands={props.onResolveHostCommands}
                    onOpenInView={props.onOpenInView}
                    chipLookup={chipLookup()}
                    seenIndex={seenIndex()}
                  />
                </SchematicContext>
              );
              return <>{revealRows() ? <Reveal>{row}</Reveal> : row}</>;
            }}
          </For>
        </div>
      </div>
      <WorkPanel
        target={panel()}
        ticks={ticks()}
        onClose={() => setPanel(null)}
        onTrace={props.onTrace}
        trail={split().trail}
        activeIds={activeIds()}
        streaming={props.streaming}
        onResolveHostCommands={props.onResolveHostCommands}
        onOpenInView={props.onOpenInView}
        chipLookup={chipLookup()}
        seenIndex={seenIndex()}
      />
    </div>
  );
}
