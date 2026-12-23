import { createMemo, Match, Show, Switch } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ActionButtons,
  ActionFrame,
  LoadingText,
  Text,
  type ActionButtonSpec,
} from "~/ui";
import { roomThread, threadToast } from "../whileShown";
import { createAskPicker } from "../askPicker";
import { couldnt } from "../couldnt";
import {
  refreshSessions,
  stopSubagent,
  subagentName,
  subagentShortName,
  type Subagent,
} from "../data";
import type { AssistantBlock, HostCommandBlock } from "../model";
import { agentState } from "../subagentRoster";
import {
  useSubagentTranscript,
  type SubagentTranscript,
} from "../subagentTranscript";
import { HostCommandCard } from "./HostCommandCard";
import { ParkDock } from "./ParkDock";

const isPendingCommand = (block: AssistantBlock): block is HostCommandBlock =>
  block.kind === "host_command" && block.command.phase === "pending";

/**
 * What the thread's sub-agents need from the operator, over the composer: nobody is in
 * their threads to answer, and one that waits there waits unseen.
 *
 * One at a time, since each settles its own run. It sits above the composer rather than
 * in its place, because the main agent isn't the one waiting and can still be written to.
 * It never takes focus.
 */
export function AgentAskDock(props: {
  /** Those waiting on the operator, in the order they are offered. */
  asking: Subagent[];
  onSettled: () => void;
}): JSX.Element {
  const picker = createAskPicker(() => props.asking);
  return (
    // Keyed by run: what is asked and what has been picked belong to one run.
    <Show when={picker.shown()?.runId} keyed>
      {(runId) => {
        // Held through the unmount: the agent leaves the list before this does.
        const agent = createMemo<Subagent | undefined>(
          (prev) => props.asking.find((each) => each.runId === runId) ?? prev,
        );
        return (
          <Show when={agent()}>
            {(asking) => (
              <StreamedAsk
                agent={asking()}
                onSettled={() => props.onSettled()}
                next={
                  props.asking.length > 1
                    ? {
                        label: `Next · ${picker.position()} of ${props.asking.length}`,
                        onClick: picker.next,
                      }
                    : undefined
                }
              />
            )}
          </Show>
        );
      }}
    </Show>
  );
}

/** An ask whose agent has no view on screen, so nothing else is reading its thread. */
function StreamedAsk(props: {
  agent: Subagent;
  onSettled: () => void;
  next?: ActionButtonSpec;
}): JSX.Element {
  const transcript = useSubagentTranscript(
    () => props.agent,
    () => props.onSettled(),
  );
  return (
    <div class="mb-2">
      <AgentAsk
        agent={props.agent}
        transcript={transcript}
        onSettled={() => props.onSettled()}
        next={props.next}
      />
    </div>
  );
}

/** One sub-agent's ask, answered through its own stream. */
export function AgentAsk(props: {
  agent: Subagent;
  transcript: SubagentTranscript;
  onSettled: () => void;
  next?: ActionButtonSpec;
}): JSX.Element {
  const stream = () => props.transcript.stream;
  const stop = async (): Promise<void> => {
    const say = threadToast(roomThread());
    try {
      await stopSubagent(props.agent.conversationId);
    } catch (err) {
      say.error(couldnt(`stop ${subagentShortName(props.agent)}`, err));
    }
    settled();
  };
  /** Commands waiting for a yes, which the stream keeps as terminals and not as a park. */
  const waitingCommands = createMemo(() => {
    const asking = stream().messages.findLast((m) =>
      m.blocks?.some(isPendingCommand),
    );
    if (!asking) return undefined;
    return {
      messageId: asking.id,
      commands: (asking.blocks ?? []).flatMap((b) =>
        isPendingCommand(b) ? [b.command] : [],
      ),
    };
  });
  const settle = async (
    ...answer: Parameters<SubagentTranscript["stream"]["resolvePark"]>
  ): Promise<boolean> => {
    const accepted = await stream().resolvePark(...answer);
    settled();
    return accepted;
  };
  const settleCommands = async (
    ...answer: Parameters<SubagentTranscript["stream"]["resolveHostCommands"]>
  ): Promise<void> => {
    await stream().resolveHostCommands(...answer);
    settled();
  };
  const settled = (): void => {
    props.onSettled();
    // The rail marks this thread as waiting for as long as the ask is open.
    refreshSessions();
  };
  return (
    <Show
      when={stream().park()}
      fallback={
        <ActionFrame
          tone={
            agentState(props.agent) === "question" ? "question" : "approval"
          }
          title={subagentName(props.agent)}
        >
          <div class="px-3 py-3">
            <Switch
              fallback={<LoadingText label="Reading what it is asking for" />}
            >
              <Match when={waitingCommands()}>
                {(waiting) => (
                  <HostCommandCard
                    commands={waiting().commands}
                    onSubmit={(decisions) =>
                      settleCommands(waiting().messageId, decisions)
                    }
                  />
                )}
              </Match>
              <Match when={props.transcript.failed()}>
                <Text variant="body" tone="alert">
                  Couldn't read what it is asking for.{" "}
                  {props.transcript.failure()}
                </Text>
              </Match>
            </Switch>
          </div>
          {/* Offered unread too, or one bad read would hold back every other ask. */}
          <div class="flex justify-end border-t border-line">
            <ActionButtons
              buttons={[
                { label: "Stop sub-agent", onClick: () => void stop() },
                ...(props.next ? [props.next] : []),
                ...(props.transcript.failed()
                  ? [
                      {
                        label: "Retry",
                        primary: true,
                        onClick: () => props.transcript.retry(),
                      },
                    ]
                  : []),
              ]}
            />
          </div>
        </ActionFrame>
      }
    >
      {(park) => (
        <ParkDock
          park={park()}
          who={subagentName(props.agent)}
          draft={stream().parkDraft()}
          onDraft={stream().patchParkDraft}
          onStop={() => void stop()}
          onSubmit={(settlement) => settle(park().messageId, settlement)}
          next={props.next}
        />
      )}
    </Show>
  );
}
