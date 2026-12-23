import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag } from "~/ui";
import type { SkillSummary } from "../model";

/** What sets a skill apart from a published one the operator wrote. */
export function SkillStateFlags(props: {
  skill: Pick<SkillSummary, "source" | "published" | "pinned">;
}): JSX.Element {
  return (
    <>
      <Show when={props.skill.source !== "authored"}>
        <StatusFlag>{props.skill.source}</StatusFlag>
      </Show>
      <Show when={!props.skill.published}>
        <StatusFlag>Draft</StatusFlag>
      </Show>
      <Show when={props.skill.pinned}>
        <StatusFlag>Pinned</StatusFlag>
      </Show>
    </>
  );
}
