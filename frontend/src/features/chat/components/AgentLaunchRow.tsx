import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, cx, MetClock, Text } from "~/ui";
import type { AgentDirectory } from "../agentDirectory";
import { subagentName } from "../data";
import type { ToolInvocation } from "../model";
import { nowLine, stateSpec } from "../subagentRoster";
import { Sep } from "./ProcessRow";
import { Socket } from "./Socket";

/**
 * Where a sub-agent was launched, following it from there: its name, what state it is in,
 * and what it is on. Once it has reported, the row links to the report, which stays where
 * it arrived.
 *
 * Always two lines, whatever it has to say: the roster is re-read every few seconds, and a
 * row that grew would push the text being read.
 */
export function AgentLaunchRow(props: {
  tool: ToolInvocation;
  directory: AgentDirectory;
}): JSX.Element {
  const agent = () => props.directory.find(props.tool.agent);
  const state = () => {
    const who = agent();
    return who && stateSpec(who, props.directory.parentName(who));
  };
  const report = () =>
    agent()?.endedAt && props.tool.agent
      ? props.directory.reportOf(props.tool.agent)
      : undefined;
  return (
    <div class="flex items-start gap-2 pr-1.5 hover:bg-raised">
      <button
        type="button"
        disabled={!agent()}
        onClick={() => {
          const who = agent();
          if (who) props.directory.open(who);
        }}
        class="flex min-w-0 flex-1 flex-col text-left"
      >
        <span class="flex h-6 w-full min-w-0 items-center gap-2">
          <Socket icon="agents" frame="out" lead />
          <span
            aria-hidden="true"
            class={cx("size-2 shrink-0", state()?.glyph ?? "bg-mark")}
          />
          <Text variant="micro" tone="bright" class="min-w-0 truncate">
            {(() => {
              const who = agent();
              return who ? subagentName(who) : props.tool.agent;
            })()}
          </Text>
          <Show when={state()}>
            {(s) => (
              <>
                <Sep />
                <Text variant="micro" tone={s().tone} class="shrink-0">
                  {s().word}
                </Text>
              </>
            )}
          </Show>
        </span>
        {/* 32px is the socket and its gap, so the line starts under the name's square. */}
        <Text variant="micro" tone="dim" class="block h-5 truncate pl-8">
          {(() => {
            const who = agent();
            return who ? nowLine(who) : (props.tool.detail ?? "");
          })()}
        </Text>
      </button>
      <span class="flex h-6 shrink-0 items-center gap-2">
        <Show when={report()}>
          {(id) => (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => props.directory.scrollTo(id())}
            >
              Report
            </Button>
          )}
        </Show>
        <Show when={agent()}>
          {(who) => (
            <MetClock
              startedAt={who().startedAt}
              endedAt={who().endedAt}
              variant="micro"
              tone="dim"
              prefix={false}
            />
          )}
        </Show>
      </span>
    </div>
  );
}
