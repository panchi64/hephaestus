import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag } from "~/ui";
import { agentState, isAwaitingPublish, type Agent } from "../model";

/** What sets an agent apart from a published, working one: a draft, or a name that
 *  resolves to a higher-precedence agent. `awaiting` also says when an agent-authored
 *  draft is waiting on the operator. */
export function AgentStateFlags(props: {
  agent: Agent;
  awaiting?: boolean;
}): JSX.Element {
  const state = () => agentState(props.agent);
  return (
    <>
      <Show when={props.awaiting && isAwaitingPublish(props.agent)}>
        <StatusFlag status="info">Awaiting publish</StatusFlag>
      </Show>
      <Show when={state() === "draft"}>
        <StatusFlag>Draft</StatusFlag>
      </Show>
      <Show when={state() === "shadowed"}>
        <StatusFlag>Shadowed</StatusFlag>
      </Show>
    </>
  );
}
