import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag } from "~/ui";
import {
  hasPendingDraft,
  isAgentDrafted,
  pluginState,
  type Plugin,
} from "../model";

/** What sets a plugin apart from a published one: it is disabled or a draft, a newer
 *  draft is waiting on review, or an agent wrote it. */
export function PluginStateFlags(props: { plugin: Plugin }): JSX.Element {
  const state = () => pluginState(props.plugin);
  return (
    <>
      <Show when={state() !== "published"}>
        <StatusFlag>{state() === "draft" ? "Draft" : "Disabled"}</StatusFlag>
      </Show>
      <Show when={hasPendingDraft(props.plugin) && state() !== "draft"}>
        <StatusFlag status="info">Draft awaiting review</StatusFlag>
      </Show>
      <Show when={isAgentDrafted(props.plugin)}>
        <StatusFlag>Drafted by an agent</StatusFlag>
      </Show>
    </>
  );
}
