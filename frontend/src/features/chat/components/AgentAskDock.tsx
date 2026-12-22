import { createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ActionButtons,
  ActionFrame,
  LoadingText,
  Text,
  toast,
  type ActionButtonSpec,
} from "~/ui";
import { createAskPicker } from "../askPicker";
import {
  refreshSessions,
  stopSubagent,
  subagentName,
  type Subagent,
} from "../data";
import { agentState } from "../subagentRoster";
import {
  useSubagentTranscript,
  type SubagentTranscript,
} from "../subagentTranscript";
import { ParkDock } from "./ParkDock";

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
    if (!(await stopSubagent(props.agent.conversationId)))
      toast.error("That agent could not be stopped.");
    settled();
  };
  const settle = async (
    ...answer: Parameters<SubagentTranscript["stream"]["resolvePark"]>
  ): Promise<void> => {
    await stream().resolvePark(...answer);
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
            <Show
              when={props.transcript.failed()}
              fallback={<LoadingText label="Reading what it is asking for" />}
            >
              <Text variant="body" tone="alert">
                What it is asking for could not be read.
              </Text>
            </Show>
          </div>
          {/* Offered unread too, or one bad read would hold back every other ask. */}
          <div class="flex justify-end border-t border-line">
            <ActionButtons
              buttons={[
                { label: "Stop agent", onClick: () => void stop() },
                ...(props.next ? [props.next] : []),
                ...(props.transcript.failed()
                  ? [
                      {
                        label: "Try again",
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
