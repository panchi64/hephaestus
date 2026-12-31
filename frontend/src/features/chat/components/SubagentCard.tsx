import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, MetClock, Text, cx } from "~/ui";
import { isLive, subagentName, type Subagent } from "../data";
import {
  agentState,
  fullness,
  gaugeTone,
  nowLine,
  stateSpec,
  type AgentState,
} from "../subagentRoster";

/** Working: the live edge. Asking: the action tier's echo. Inset shadows cost no layout. */
const EDGE: Partial<Record<AgentState, string>> = {
  running: "shadow-[inset_1px_0_0_var(--color-info)]",
  approval: "bg-warn/5 shadow-[inset_2px_0_0_var(--color-warn)]",
  question: "bg-info/5 shadow-[inset_2px_0_0_var(--color-info)]",
  cancelled: "opacity-60",
  stopped: "opacity-60",
};

const GAUGE_FILL = {
  default: "bg-text",
  warn: "bg-warn",
  alert: "bg-alert",
} as const;

/** One sub-agent as a ledger row: who, in what state, what it was asked and what it is on,
 *  and how much room and time it has used. The rest is one click away. */
export function SubagentCard(props: {
  subagent: Subagent;
  /** What the agent that launched it is called. */
  parent: string;
  onOpen: () => void;
  /** How many levels it sits below the top of the roster. */
  level: number;
  onStop: () => void;
}): JSX.Element {
  const s = () => props.subagent;
  const state = () => stateSpec(s(), props.parent);
  const full = () => fullness(s());
  const tone = () => gaugeTone(full() ?? 0);
  return (
    <div
      class={cx(
        "flex items-start gap-1 pr-1 hover:bg-raised",
        EDGE[agentState(s())],
      )}
    >
      <button
        type="button"
        onClick={() => props.onOpen()}
        class="flex min-w-0 flex-1 gap-2 py-2 pl-3 text-left"
        style={{ "margin-left": `${props.level * 12}px` }}
      >
        <Show when={props.level > 0}>
          <Text variant="micro" tone="mark" aria-hidden="true">
            └
          </Text>
        </Show>
        <span
          aria-hidden="true"
          class={cx("mt-1.5 size-2 shrink-0", state().glyph)}
        />
        {/* Under `@md` the readouts are a line below the name; above it, a side column. */}
        <span class="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)] content-start gap-y-0.5 @md:grid-cols-[minmax(0,1fr)_3.5rem] @md:gap-x-2">
          {/* Wraps, so a narrow panel moves the state below the name, not over it. */}
          <span class="flex min-w-0 flex-wrap items-baseline gap-x-2 @md:col-start-1">
            <Text variant="label" tone="bright" class="max-w-full truncate">
              {subagentName(s())}
            </Text>
            <Text variant="micro" tone={state().tone} class="shrink-0">
              {state().word}
            </Text>
          </span>
          <span class="flex items-center gap-2 @md:col-start-2 @md:row-span-3 @md:row-start-1 @md:flex-col @md:items-end @md:gap-1">
            <MetClock
              startedAt={s().startedAt}
              endedAt={s().endedAt}
              variant="micro"
              tone="dim"
              prefix={false}
            />
            {/* `!== null`: one that has just started rounds to 0, which is falsy. */}
            <Show when={full() !== null}>
              <Text
                variant="micro"
                tone={tone() === "default" ? "dim" : tone()}
                class="tabular-nums"
              >
                {full()}%
              </Text>
              <span
                role="meter"
                aria-valuenow={full() ?? 0}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Context used"
                class="relative h-0.5 w-14 bg-line"
              >
                <span
                  class={cx("absolute inset-y-0 left-0", GAUGE_FILL[tone()])}
                  style={{ width: `${full() ?? 0}%` }}
                />
              </span>
            </Show>
          </span>
          <Text
            variant="body"
            tone={isLive(s()) ? "default" : "dim"}
            class="line-clamp-2 break-words @md:col-start-1"
          >
            {s().task}
          </Text>
          <Show when={nowLine(s()) !== s().task}>
            <Text
              variant="micro"
              tone={s().status === "failed" ? "alert" : "dim"}
              class="truncate @md:col-start-1"
            >
              {nowLine(s())}
            </Text>
          </Show>
        </span>
      </button>
      {/* A sibling of the row's button, so no control nests in another. The slot is held
          on a finished row, to keep the readouts in one column. */}
      <span class="flex w-8 shrink-0 justify-center pt-1">
        <Show when={isLive(s())}>
          <Button
            variant="ghost"
            size="sm"
            leading="stop"
            aria-label={`Stop ${subagentName(s())}`}
            title="Stop"
            onClick={() => props.onStop()}
          />
        </Show>
      </span>
    </div>
  );
}
