import { createEffect, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { subagentName, type Subagent } from "../data";
import { agentState, type AgentState } from "../subagentRoster";

const SPOKEN: Partial<Record<AgentState, string>> = {
  approval: "needs your approval",
  question: "has a question for you",
  done: "reported",
  failed: "failed",
};

/** Says out loud when a sub-agent finishes, fails or needs the operator. Changes only:
 *  the roster is re-read every few seconds, and what was already so on opening a thread
 *  is not news. */
export function AgentAnnouncer(props: {
  conversationId: string | null;
  agents: Subagent[];
}): JSX.Element {
  // An object, so the same words again are a new message: only a new node is spoken.
  const [message, setMessage] = createSignal<{ text: string } | null>(null);
  createEffect(
    () => ({
      thread: props.conversationId,
      states: new Map(
        props.agents.map((agent) => [
          agent.id,
          { name: subagentName(agent), state: agentState(agent) },
        ]),
      ),
    }),
    (now, prev) => {
      if (!prev || prev.thread !== now.thread) return;
      const said = [...now.states].flatMap(([id, { name, state }]) => {
        const was = prev.states.get(id)?.state;
        const spoken = SPOKEN[state];
        return was && was !== state && spoken ? [`${name} ${spoken}.`] : [];
      });
      if (said.length > 0) setMessage({ text: said.join(" ") });
    },
  );
  return (
    <div role="status" aria-live="polite" class="sr-only">
      <Show when={message()} keyed>
        {(said) => <span>{said.text}</span>}
      </Show>
    </div>
  );
}
