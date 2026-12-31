import { For, Show, createMemo, createSignal, untrack } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Reveal } from "~/ui";
import type { AssistantBlock } from "../model";
import {
  groupBlocks,
  liveToolGroupIds,
  opensOntoSomething,
  splitTurn,
} from "../blocks";
import type { ViewItem } from "../viewport/viewItems";
import {
  LANE_PX,
  MARGIN_GAP_PX,
  STACK_PX,
  useWorkPlacement,
} from "../workPlacement";
import { workTicks, type Progress } from "../workShape";
import { BlockRow, type ChipLookupEntry, type RowHandlers } from "./BlockRow";
import { createWorkFold } from "./createWorkFold";
import { SchematicContext, createAdoptedOpen } from "./ProcessRow";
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

  const chipLookup = createMemo(() => {
    const items = props.viewItems?.() ?? [];
    const map = new Map<string, ChipLookupEntry>();
    items.forEach((item, index) => map.set(item.key, { item, index }));
    return map;
  });
  // -1 when unset, or when a rewind took the item away.
  const seenIndex = createMemo(() => {
    const items = props.viewItems?.() ?? [];
    const key = props.seenKey?.() ?? null;
    return key ? items.findIndex((i) => i.key === key) : -1;
  });
  // The tail is live by position and a group with a call in flight by state: parallel calls
  // make those different groups.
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
  const strip = createAdoptedOpen({
    get open() {
      return props.forceOpen;
    },
  });
  const hasWork = () => ticks().length > 0;
  const opens = createMemo(() => opensOntoSomething(split().trail));
  const inLane = () =>
    hasWork() && placement() === "lane" && (props.streaming || open());
  const inMargin = () => hasWork() && placement() !== "strip";
  const inStrip = () => hasWork() && placement() === "strip";
  const written = () =>
    hasWork() &&
    opens() &&
    (inStrip() ? strip.open() : props.forceOpen === true);
  const fold = createWorkFold({
    trail: () => split().trail,
    ticks,
    progress,
    roomy: () => placement() === "lane",
    shown: inLane,
    open,
  });

  // Whether rows materialize as they arrive, which a turn read from history must not (§8).
  // Latched: following `streaming`, the wrapper would change as the run ended and flash it all.
  const revealRows = createMemo<boolean | undefined>(
    (latched) => latched ?? Boolean(props.streaming),
  );

  return (
    <div>
      <Show when={inStrip()}>
        <WorkStrip
          ticks={ticks()}
          opens={opens()}
          open={written()}
          onToggle={strip.toggle}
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
      <div ref={fold.hostRef} class="relative flex min-h-6">
        <Show when={inLane()}>
          <div
            class="shrink-0"
            style={{
              width: `${LANE_PX}px`,
              "padding-right": `${STACK_PX}px`,
              "margin-left": `${-(LANE_PX + MARGIN_GAP_PX)}px`,
              "margin-right": `${MARGIN_GAP_PX}px`,
            }}
          >
            <WorkLane
              units={fold.written()}
              ticks={ticks()}
              progress={progress()}
              rowsRef={fold.rowsRef}
              unitRef={fold.unitRef}
              onToggle={toggle}
              onOpenStretch={(stretch, from) => setPanel({ from, stretch })}
              onTrace={props.onTrace}
            />
          </div>
        </Show>
        <Show when={inMargin()}>
          <div
            class="absolute inset-y-0 right-full"
            style={{ "margin-right": `${MARGIN_GAP_PX}px` }}
          >
            <WorkRibbon
              ticks={fold.stack()}
              opens={opens() && fold.stack().length > 0}
              open={placement() === "lane" ? open() : panel() !== null}
              onOpen={(from) => {
                if (placement() === "lane") toggle();
                else setPanel({ from });
              }}
            />
          </div>
        </Show>
        <div class="min-w-0 flex-1">
          <div ref={fold.messageRef}>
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
                      dim={split().dimId === group().id}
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
