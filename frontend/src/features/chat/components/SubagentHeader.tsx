import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, cx, Icon, MetClock, Popover, Text, Tooltip } from "~/ui";
import { isLive, subagentName, type Subagent } from "../data";
import { fullness, gaugeTone, stateSpec } from "../subagentRoster";

/** Who the open sub-agent is and how it is doing, with the way back to the list and across
 *  to the others. What it was launched as is in its brief. */
export function SubagentHeader(props: {
  agent: Subagent;
  /** The sub-agents its name's menu offers. */
  roster: Subagent[];
  parentOf: (agent: Subagent) => string;
  onSelect: (id: string | null) => void;
}): JSX.Element {
  const state = () => stateSpec(props.agent, props.parentOf(props.agent));
  const full = () => fullness(props.agent);
  const fullTone = () => {
    const tone = gaugeTone(full() ?? 0);
    return tone === "default" ? "dim" : tone;
  };
  return (
    <header class="flex shrink-0 items-start gap-1 px-2 pt-2 pb-1">
      <Tooltip label="All sub-agents" side="bottom">
        <Button
          variant="ghost"
          size="sm"
          leading="chevron-left"
          aria-label="All sub-agents"
          onClick={() => props.onSelect(null)}
        />
      </Tooltip>
      {/* The readouts wrap below the name before the name is cut short. */}
      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2">
        <AgentSwitcher
          agent={props.agent}
          roster={props.roster}
          parentOf={props.parentOf}
          onSelect={props.onSelect}
        />
        <div class="flex min-h-6 flex-wrap items-center gap-x-3 px-1">
          <Text variant="micro" tone={state().tone}>
            {state().word}
          </Text>
          <MetClock
            startedAt={props.agent.startedAt}
            endedAt={props.agent.endedAt}
            variant="micro"
            tone="dim"
            prefix={false}
          />
          {/* `!== null`: one that has just started rounds to 0, which is falsy. */}
          <Show when={full() !== null}>
            <Text variant="micro" tone={fullTone()} class="tabular-nums">
              {full()}% context
            </Text>
          </Show>
        </div>
      </div>
    </header>
  );
}

/** What can be done with the open sub-agent, for the end of its tab strip. */
export function SubagentActions(props: {
  agent: Subagent;
  onStop: () => void;
  onOpenThread: () => void;
}): JSX.Element {
  const threadLabel = () =>
    props.agent.opened ? "Go to thread" : "Open as thread";
  return (
    <span class="flex items-center gap-1">
      <Show when={isLive(props.agent)}>
        <Tooltip label="Stop" side="bottom">
          <Button
            variant="ghost"
            size="sm"
            leading="stop"
            aria-label={`Stop ${subagentName(props.agent)}`}
            onClick={() => props.onStop()}
          />
        </Tooltip>
      </Show>
      <Tooltip label={threadLabel()} side="bottom">
        <Button
          variant="ghost"
          size="sm"
          leading="chat"
          aria-label={threadLabel()}
          onClick={() => props.onOpenThread()}
        />
      </Tooltip>
    </span>
  );
}

function AgentSwitcher(props: {
  agent: Subagent;
  roster: Subagent[];
  parentOf: (agent: Subagent) => string;
  onSelect: (id: string) => void;
}): JSX.Element {
  const name = (): JSX.Element => (
    <Text variant="body" tone="bright" class="min-w-0 truncate">
      {subagentName(props.agent)}
    </Text>
  );
  return (
    <Show
      when={props.roster.length > 1}
      fallback={<div class="flex h-6 min-w-0 items-center px-1">{name()}</div>}
    >
      <Popover
        class="max-w-full"
        panelClass="max-w-96 overflow-y-auto py-1"
        trigger={({ open, setOpen }) => (
          <button
            type="button"
            aria-haspopup="menu"
            aria-expanded={open() ? "true" : "false"}
            title={subagentName(props.agent)}
            onClick={() => setOpen(true)}
            class="flex h-6 max-w-full min-w-0 items-center gap-1 px-1 hover:bg-raised"
          >
            {name()}
            <Icon name="chevron-down" size={12} class="shrink-0 text-dim" />
          </button>
        )}
        panel={({ close }) => (
          <div role="menu" aria-label="Sub-agents">
            <For each={props.roster} keyed={(each) => each.id}>
              {(each) => {
                const current = () => each().id === props.agent.id;
                const spec = () => stateSpec(each(), props.parentOf(each()));
                return (
                  <button
                    type="button"
                    role="menuitem"
                    aria-current={current() ? "true" : undefined}
                    onClick={() => {
                      close();
                      props.onSelect(each().id);
                    }}
                    class={cx(
                      "flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-raised",
                      current() && "heph-selected-edge bg-raised",
                    )}
                  >
                    <span
                      aria-hidden="true"
                      class={cx("size-2 shrink-0", spec().glyph)}
                    />
                    <Text
                      variant="label"
                      tone={current() ? "bright" : "default"}
                      class="min-w-0 truncate"
                    >
                      {subagentName(each())}
                    </Text>
                    <Text
                      variant="micro"
                      tone={spec().tone}
                      class="ml-auto shrink-0 pl-3"
                    >
                      {spec().word}
                    </Text>
                  </button>
                );
              }}
            </For>
          </div>
        )}
      />
    </Show>
  );
}
