import { For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text } from "~/ui";
import type { Note } from "../groups";

/** What the operator should know about an export or a restore, a line each. */
export function Notes(props: { notes: Note[] }): JSX.Element {
  return (
    <For each={props.notes}>
      {(note) => (
        <Text variant="caption" tone={note.tone}>
          {note.text}
        </Text>
      )}
    </For>
  );
}
