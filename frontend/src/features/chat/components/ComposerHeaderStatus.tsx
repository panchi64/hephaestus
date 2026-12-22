import { Match, Show, Switch, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { MetClock, type ActionTone, type Status } from "~/ui";
import type { ChatActivity, ChatOutcome } from "../model";
import type { RunClock, RunQueue } from "../stream/fold";
import { resolveRunState, runStateSpec } from "../runState";
import { activityLabel, type RosterCounts } from "../subagentRoster";

export interface ComposerHeaderStatusProps {
  /** The thread's name, or null for one not yet created. */
  title: () => string | null;
  /** The room's stream is driving a run: a turn, or a compaction started by hand. */
  streaming: () => boolean;
  /** Stop was pressed and the run has not let go yet. */
  stopping: () => boolean;
  compacting: () => boolean;
  /** The run's model request failed and is being sent again. */
  retrying: () => boolean;
  /** The live run's transport gave up reconnecting. */
  detached: () => boolean;
  runClock: () => RunClock | null;
  runQueue: () => RunQueue | null;
  /** The backend's status for this thread's live run, when it has one. */
  activity: () => ChatActivity | undefined;
  /** What an `awaiting_input` run is parked on. */
  awaitingKind: () => ActionTone | undefined;
  /** How this thread's last terminal run ended, when the backend still remembers. */
  lastOutcome: () => ChatOutcome | undefined;
  /** The thread's live sub-agents, which go on after its own turn has ended. */
  agents: () => RosterCounts;
  onAgents: () => void;
}

/* One Status → text colour, as the plate's pieces carry their own tone. The plate is
   mono already, so a `Text` here would restate a size it cannot change. */
const STATUS_CLASS: Record<Status, string> = {
  idle: "",
  live: "text-nominal",
  nominal: "text-nominal",
  warn: "text-warn",
  alert: "text-alert",
  info: "text-info",
  queue: "text-queue",
};

/**
 * The thread's state, or its name at rest. The order of the cases is precedence:
 * `Disconnected` outranks the run, which is still guarded as in flight with nothing listening.
 */
export function ComposerHeaderStatus(
  props: ComposerHeaderStatusProps,
): JSX.Element {
  const atRest = createMemo(() => {
    const s = resolveRunState(props.activity(), props.lastOutcome());
    return s && s !== "done"
      ? runStateSpec(s, props.awaitingKind())
      : undefined;
  });
  const name = () => props.title() ?? "New thread";
  const agents = createMemo(() => activityLabel(props.agents()));
  const agentsButton = (): JSX.Element => (
    <button
      type="button"
      class={[
        "uppercase hover:text-bright",
        props.agents().asking > 0 ? "text-warn" : "",
      ]}
      onClick={() => props.onAgents()}
    >
      {agents()}
    </button>
  );

  return (
    <Switch fallback={<Named name={name()}>ready</Named>}>
      <Match when={props.stopping()}>Stopping</Match>
      <Match when={props.detached()}>
        <span class="text-alert">Disconnected</span>
      </Match>
      <Match when={props.streaming() && props.runQueue()}>
        {(queue) => (
          <>{`waiting for ${queue().endpoint} · #${queue().position}`}</>
        )}
      </Match>
      <Match when={props.streaming()}>
        {props.retrying()
          ? "Retrying"
          : props.compacting()
            ? "Compacting"
            : "Streaming"}
        <Show when={props.runClock()?.step}>
          {(step) => <>{` · step ${step()}`}</>}
        </Show>
        <Show when={agents()}> · {agentsButton()}</Show>
      </Match>
      <Match when={agents()}>
        <Named name={name()}>{agentsButton()}</Named>
      </Match>
      <Match when={atRest()}>
        {(s) => (
          <Named name={name()}>
            <span class={STATUS_CLASS[s().status]}>{s().readout}</span>
          </Named>
        )}
      </Match>
    </Switch>
  );
}

/** The thread's name, then how it stands. The name is what gives way on a narrow plate. */
function Named(props: { name: string; children: JSX.Element }): JSX.Element {
  return (
    <span class="flex min-w-0">
      <span class="min-w-0 truncate">{props.name}</span>
      <span class="shrink-0 whitespace-pre"> · {props.children}</span>
    </span>
  );
}

export interface ComposerHeaderAsideProps {
  streaming: () => boolean;
  runClock: () => RunClock | null;
  /** Messages waiting in the conversation's inbox. */
  queued: () => number;
  /** Whether the dock listing them is open. */
  queuedOpen: () => boolean;
  onToggleQueued: () => void;
  /** A worktree thread's branch, when it has one. */
  branch: () => string | undefined;
}

/** The clock runs from the backend's `run.started` instant and is never estimated. */
export function ComposerHeaderAside(
  props: ComposerHeaderAsideProps,
): JSX.Element {
  return (
    <Switch>
      <Match when={props.queued()}>
        {(count) => (
          <button
            type="button"
            class={[
              "uppercase hover:text-bright",
              props.queuedOpen() ? "text-bright" : "text-warn",
            ]}
            aria-expanded={props.queuedOpen() ? "true" : "false"}
            aria-label={`${count()} queued, ${props.queuedOpen() ? "hide" : "show"}`}
            onClick={props.onToggleQueued}
          >
            {count()} queued
          </button>
        )}
      </Match>
      <Match when={props.streaming() && props.runClock()}>
        {(clock) => (
          <MetClock
            variant="meta"
            startedAt={clock().startedAt}
            prefix={false}
          />
        )}
      </Match>
      <Match when={!props.streaming() && props.branch()}>
        {(branch) => <span class="normal-case">{branch()}</span>}
      </Match>
    </Switch>
  );
}
